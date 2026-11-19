"""Pipeline de errores HTTP (S19, S27): todo error responde `{"codigo": "...", "mensaje": "..."}`.

- Regla de negocio, entrada inválida o recurso inexistente → 400 (nunca 422; D2: el 404
  queda solo para un path que no existe).
- Conflicto de estado o de datos → 409.
- Sin token → 401 · rol insuficiente o recurso ajeno → 403.
- Cuerpo demasiado grande → 413 · tipo de contenido no soportado → 415.
- Base de datos inalcanzable → 503 `SERVICIO_NO_DISPONIBLE`.
- Cualquier otra excepción es un bug: 500 `ERROR_INTERNO` con mensaje fijo, sin detalles.

Los códigos y mensajes genéricos salen del catálogo común (`errores_genericos.py`, D2.1).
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
from catering.presentation.api import errores_genericos as genericos
from catering.presentation.api.errores_genericos import ErrorGenerico

logger = logging.getLogger(__name__)

MENSAJE_ERROR_INTERNO = genericos.ERROR_INTERNO.mensaje
MENSAJE_SERVICIO_NO_DISPONIBLE = genericos.SERVICIO_NO_DISPONIBLE.mensaje
MENSAJE_CONFLICTO_DE_DATOS = genericos.CONFLICTO_DE_DATOS.mensaje

# Única tabla de errores de dominio: `codigo` → status HTTP. Lo que no figura aquí es 400.
STATUS_POR_CODIGO: dict[str, int] = {
    "ANTICIPACION_INSUFICIENTE": 400,
    "FECHA_FUERA_DE_RANGO": 400,
    "DURACION_INVALIDA": 400,
    "FECHAS_INVALIDAS": 400,
    "FECHA_FUERA_DEL_RANGO_ADMITIDO": 400,
    "FECHA_INICIO_ILEGIBLE": 400,
    "ID_INVALIDO": 400,
    # D2: un id bien formado que no existe es 400 con el código de su entidad.
    "CALENDARIO_NO_ENCONTRADO": 400,
    "ENTREGA_NO_ENCONTRADA": 400,
    "DIRECCION_HABITUAL_NO_ENCONTRADA": 400,
    "PACIENTE_SIN_CALENDARIO_ACTIVO": 400,
    "ENTREGA_NO_MODIFICABLE": 409,
    "CALENDARIO_INACTIVO": 409,
    "DIRECCION_HABITUAL_DUPLICADA": 409,
    "CALENDARIO_SOLAPADO": 409,
    # Solo viaja en calendario.rechazado (S22); si llegara a un endpoint sería un conflicto.
    "CONTRATO_ANULADO": 409,
}

# INC-34: índices de la base que respaldan una regla de negocio → (`codigo`, mensaje fijo).
# Los frena una carrera que el dominio no vio; el cliente recibe el mismo código que la regla.
_ERRORES_POR_RESTRICCION: dict[str, tuple[str, str]] = {
    "uq_calendarios_paciente_activo": (
        "CALENDARIO_SOLAPADO",
        "El paciente ya tiene un calendario activo.",
    ),
    "uq_direcciones_calendario_nombre": (
        "DIRECCION_HABITUAL_DUPLICADA",
        "Ya existe una dirección habitual con ese nombre en el calendario.",
    ),
}

# Tipos de error de Pydantic que significan "esto no es un UUID".
_TIPOS_UUID_INVALIDO = frozenset({"uuid_parsing", "uuid_type", "uuid_version"})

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


def respuesta_generica(error: ErrorGenerico, headers: dict[str, str] | None = None) -> JSONResponse:
    return respuesta_de_error(error.status, error.codigo, error.mensaje, headers)


async def manejar_error_de_dominio(_: Request, exc: CateringDomainError) -> JSONResponse:
    return respuesta_de_error(STATUS_POR_CODIGO.get(exc.codigo, 400), exc.codigo, str(exc))


def _campo(loc: tuple) -> str | None:
    """Último nombre de campo de la ubicación de Pydantic (`("body", "x", 0)` → `x`)."""
    nombres = [parte for parte in loc[1:] if isinstance(parte, str)]
    return nombres[-1] if nombres else None


async def manejar_validacion(request: Request, exc: RequestValidationError) -> JSONResponse:
    # D2.1: un mensaje fijo por caso, sin el texto en inglés de Pydantic; el detalle queda en el log.
    errores = exc.errors()
    logger.info("Solicitud inválida en %s: %s", request.url.path, errores)
    primero = errores[0] if errores else {}
    loc = tuple(primero.get("loc", ()))
    campo = _campo(loc)
    if campo and loc[0] in ("path", "query") and primero.get("type") in _TIPOS_UUID_INVALIDO:
        return respuesta_de_error(400, "ID_INVALIDO", genericos.mensaje_id_invalido(campo))
    if campo:
        return respuesta_de_error(
            400, genericos.SOLICITUD_INVALIDA.codigo, genericos.mensaje_campo_invalido(campo)
        )
    return respuesta_generica(genericos.SOLICITUD_INVALIDA)


async def manejar_valor_invalido(request: Request, exc: ValueError) -> JSONResponse:
    # Los value objects del dominio validan su entrada con ValueError (p. ej. dirección vacía);
    # su texto no viaja al cliente (D2.1).
    # Un `ValidationError` de Pydantic aquí no viene del cliente (eso es RequestValidationError):
    # es un modelo de respuesta mal construido, o sea un bug.
    if isinstance(exc, ValidationError):
        return await manejar_error_inesperado(request, exc)
    logger.info("Valor inválido en %s: %s", request.url.path, exc)
    return respuesta_generica(genericos.VALOR_INVALIDO)


async def manejar_http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    headers = getattr(exc, "headers", None)
    codigo = getattr(exc, "codigo", None)
    if codigo is not None:
        return respuesta_de_error(exc.status_code, codigo, str(exc.detail), headers)
    generico = genericos.POR_STATUS.get(exc.status_code)
    if generico is None:
        generico = genericos.SOLICITUD_INVALIDA if exc.status_code < 500 else genericos.ERROR_INTERNO
    return respuesta_de_error(exc.status_code, generico.codigo, generico.mensaje, headers)


def _sqlstate(exc: DBAPIError) -> str:
    """SQLSTATE de PostgreSQL; el adaptador de asyncpg lo deja en `orig.sqlstate`."""
    valor = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    return valor if isinstance(valor, str) else ""


def _restriccion(exc: DBAPIError) -> str | None:
    """Nombre de la restricción violada. El adaptador de SQLAlchemy envuelve el error de
    asyncpg, que trae `constraint_name`, como `__cause__` de `exc.orig`."""
    for error in (exc.orig, getattr(exc.orig, "__cause__", None)):
        nombre = getattr(error, "constraint_name", None)
        if isinstance(nombre, str):
            return nombre
    return None


def _respuesta_de_integridad(exc: DBAPIError) -> JSONResponse:
    # INC-34 (REGLAS-MINIMAS §2.2): un índice con nombre de negocio responde con el código de
    # su regla; CONFLICTO_DE_DATOS queda para las restricciones sin código propio.
    regla = _ERRORES_POR_RESTRICCION.get(_restriccion(exc) or "")
    if regla is None:
        return respuesta_generica(genericos.CONFLICTO_DE_DATOS)
    codigo, mensaje = regla
    return respuesta_de_error(STATUS_POR_CODIGO[codigo], codigo, mensaje)


async def manejar_error_de_base(request: Request, exc: DBAPIError) -> JSONResponse:
    # El adaptador de asyncpg no siempre usa la subclase de SQLAlchemy: se mira también la
    # clase SQLSTATE (22 datos, 23 integridad, 08 conexión, 57P apagado del servidor).
    sqlstate = _sqlstate(exc)
    if isinstance(exc, IntegrityError) or sqlstate.startswith("23"):
        return _respuesta_de_integridad(exc)
    if isinstance(exc, DataError) or sqlstate.startswith("22"):
        # La base rechaza un valor del cliente (texto más largo que la columna, carácter NUL…).
        return respuesta_generica(genericos.DATO_FUERA_DE_RANGO)
    if (
        isinstance(exc, (OperationalError, InterfaceError))
        or exc.connection_invalidated
        or sqlstate.startswith(("08", "57P"))
    ):
        logger.warning("Base de datos no disponible en %s: %s", request.url.path, exc)
        return respuesta_generica(genericos.SERVICIO_NO_DISPONIBLE)
    return await manejar_error_inesperado(request, exc)


async def manejar_conexion_caida(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Dependencia no disponible en %s: %r", request.url.path, exc)
    return respuesta_generica(genericos.SERVICIO_NO_DISPONIBLE)


async def manejar_error_inesperado(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Error no controlado en %s %s", request.method, request.url.path, exc_info=exc)
    return respuesta_generica(genericos.ERROR_INTERNO)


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
