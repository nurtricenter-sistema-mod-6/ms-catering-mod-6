"""Pipeline de errores HTTP (S19): todo error responde `{"codigo": "...", "mensaje": "..."}`.

- Regla de negocio o entrada inválida → 400 (nunca 422).
- Recurso inexistente → 404 · conflicto de estado o de datos → 409.
- Sin token → 401 · rol insuficiente o recurso ajeno → 403.
- Base de datos inalcanzable → 503 `SERVICIO_NO_DISPONIBLE`.
- Cualquier otra excepción es un bug: 500 `ERROR_INTERNO` con mensaje fijo, sin detalles.
"""
import logging

import asyncpg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as TimeoutDelPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from catering.domain.exceptions import CateringDomainError

logger = logging.getLogger(__name__)

MENSAJE_ERROR_INTERNO = "Ocurrió un error interno. Intente nuevamente más tarde."
MENSAJE_SERVICIO_NO_DISPONIBLE = "El servicio no está disponible en este momento. Intente más tarde."
MENSAJE_CONFLICTO_DE_DATOS = "La operación entra en conflicto con los datos existentes."

# Única tabla de errores de dominio: `codigo` → status HTTP. Lo que no figura aquí es 400.
STATUS_POR_CODIGO: dict[str, int] = {
    "ANTICIPACION_INSUFICIENTE": 400,
    "FECHA_FUERA_DE_RANGO": 400,
    "DURACION_INVALIDA": 400,
    "FECHAS_INVALIDAS": 400,
    "CALENDARIO_NO_ENCONTRADO": 404,
    "ENTREGA_NO_ENCONTRADA": 404,
    "PACIENTE_NO_ENCONTRADO": 404,
    "DIRECCION_HABITUAL_NO_ENCONTRADA": 404,
    "ENTREGA_NO_MODIFICABLE": 409,
    "CALENDARIO_INACTIVO": 409,
    "DIRECCION_HABITUAL_DUPLICADA": 409,
    "CALENDARIO_SOLAPADO": 409,
    # Solo viaja en calendario.rechazado (S22); si llegara a un endpoint sería un conflicto.
    "CONTRATO_ANULADO": 409,
}

# Código y mensaje de un `HTTPException` que no trae los suyos (ruta inexistente, 405…).
_POR_STATUS: dict[int, tuple[str, str]] = {
    400: ("SOLICITUD_INVALIDA", "La solicitud no es válida."),
    401: ("NO_AUTENTICADO", "Se requiere autenticación."),
    403: ("ACCESO_DENEGADO", "No tiene permiso para realizar esta operación."),
    404: ("RECURSO_NO_ENCONTRADO", "El recurso solicitado no existe."),
    405: ("METODO_NO_PERMITIDO", "El método HTTP no está permitido en este recurso."),
    409: ("CONFLICTO_DE_DATOS", MENSAJE_CONFLICTO_DE_DATOS),
    503: ("SERVICIO_NO_DISPONIBLE", MENSAJE_SERVICIO_NO_DISPONIBLE),
}

# Excepciones que significan "la base no responde" (S19: 503, no 500).
_ERRORES_DE_CONEXION: tuple[type[BaseException], ...] = (
    OSError,  # incluye ConnectionError y TimeoutError
    TimeoutDelPool,
    asyncpg.exceptions.PostgresConnectionError,
    asyncpg.exceptions.CannotConnectNowError,
    asyncpg.exceptions.AdminShutdownError,
    asyncpg.exceptions.CrashShutdownError,
)


class ErrorHttp(HTTPException):
    """`HTTPException` con `codigo` propio: lo lanzan la seguridad y los routers."""

    def __init__(
        self, status_code: int, codigo: str, mensaje: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(status_code=status_code, detail=mensaje, headers=headers)
        self.codigo = codigo


def respuesta_de_error(
    status_code: int, codigo: str, mensaje: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"codigo": codigo, "mensaje": mensaje}, headers=headers
    )


def _servicio_no_disponible() -> JSONResponse:
    return respuesta_de_error(503, "SERVICIO_NO_DISPONIBLE", MENSAJE_SERVICIO_NO_DISPONIBLE)


def _error_interno() -> JSONResponse:
    return respuesta_de_error(500, "ERROR_INTERNO", MENSAJE_ERROR_INTERNO)


async def manejar_error_de_dominio(_: Request, exc: CateringDomainError) -> JSONResponse:
    return respuesta_de_error(STATUS_POR_CODIGO.get(exc.codigo, 400), exc.codigo, str(exc))


async def manejar_validacion(_: Request, exc: RequestValidationError) -> JSONResponse:
    detalles = "; ".join(
        f"{'.'.join(str(parte) for parte in error.get('loc', ()))}: {error.get('msg', '')}"
        for error in exc.errors()
    )
    return respuesta_de_error(400, "SOLICITUD_INVALIDA", f"Solicitud inválida. {detalles}".strip())


async def manejar_valor_invalido(request: Request, exc: ValueError) -> JSONResponse:
    # Los value objects del dominio validan su entrada con ValueError (p. ej. dirección vacía).
    # Un `ValidationError` de Pydantic aquí no viene del cliente (eso es RequestValidationError):
    # es un modelo de respuesta mal construido, o sea un bug.
    if isinstance(exc, ValidationError):
        return await manejar_error_inesperado(request, exc)
    return respuesta_de_error(400, "SOLICITUD_INVALIDA", str(exc))


async def manejar_http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    codigo = getattr(exc, "codigo", None)
    if codigo is not None:
        mensaje = str(exc.detail)
    else:
        codigo, mensaje = _POR_STATUS.get(
            exc.status_code,
            ("SOLICITUD_INVALIDA", "La solicitud no es válida.")
            if exc.status_code < 500
            else ("ERROR_INTERNO", MENSAJE_ERROR_INTERNO),
        )
    return respuesta_de_error(exc.status_code, codigo, mensaje, getattr(exc, "headers", None))


def _sqlstate(exc: DBAPIError) -> str:
    """SQLSTATE de PostgreSQL; el adaptador de asyncpg lo deja en `orig.sqlstate`."""
    valor = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    return valor if isinstance(valor, str) else ""


async def manejar_error_de_base(request: Request, exc: DBAPIError) -> JSONResponse:
    # El adaptador de asyncpg no siempre usa la subclase de SQLAlchemy: se mira también la
    # clase SQLSTATE (22 datos, 23 integridad, 08 conexión, 57P apagado del servidor).
    sqlstate = _sqlstate(exc)
    if isinstance(exc, IntegrityError) or sqlstate.startswith("23"):
        return respuesta_de_error(409, "CONFLICTO_DE_DATOS", MENSAJE_CONFLICTO_DE_DATOS)
    if isinstance(exc, DataError) or sqlstate.startswith("22"):
        # La base rechaza un valor del cliente (texto más largo que la columna, carácter NUL…).
        return respuesta_de_error(
            400, "SOLICITUD_INVALIDA", "Algún valor de la solicitud no es válido para el sistema."
        )
    if (
        isinstance(exc, (OperationalError, InterfaceError))
        or exc.connection_invalidated
        or sqlstate.startswith(("08", "57P"))
    ):
        logger.warning("Base de datos no disponible en %s: %s", request.url.path, exc)
        return _servicio_no_disponible()
    return await manejar_error_inesperado(request, exc)


async def manejar_conexion_caida(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Dependencia no disponible en %s: %r", request.url.path, exc)
    return _servicio_no_disponible()


async def manejar_error_inesperado(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Error no controlado en %s %s", request.method, request.url.path, exc_info=exc)
    return _error_interno()


def registrar_manejadores_de_errores(app: FastAPI) -> None:
    """Instala el pipeline en la app. El de `Exception` es el residual (ServerErrorMiddleware)."""
    app.add_exception_handler(CateringDomainError, manejar_error_de_dominio)
    app.add_exception_handler(RequestValidationError, manejar_validacion)
    app.add_exception_handler(StarletteHTTPException, manejar_http)
    app.add_exception_handler(ValueError, manejar_valor_invalido)
    app.add_exception_handler(DBAPIError, manejar_error_de_base)
    for clase in _ERRORES_DE_CONEXION:
        app.add_exception_handler(clase, manejar_conexion_caida)
    app.add_exception_handler(Exception, manejar_error_inesperado)
