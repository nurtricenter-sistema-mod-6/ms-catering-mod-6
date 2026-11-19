"""Pruebas de la traducción de errores a respuestas HTTP (S19).

`presentation/api/errores.py` registra en la app un manejador por familia de
excepciones. Todos devuelven el mismo cuerpo `{"codigo": "...", "mensaje": "..."}`:
el cliente interpreta `codigo` sin parsear el mensaje.

**Por qué es una prueba unitaria y no de integración.** Starlette deja los
manejadores accesibles en `app.exception_handlers` y se pueden invocar
directamente: sin cliente HTTP y sin base de datos. `_manejador_para` reproduce la
búsqueda de Starlette (la primera clase de la MRO que tenga manejador), así que lo
que se prueba es la tabla tal como la resuelve la app real. Que FastAPI enrute de
verdad cada excepción durante una petición lo cubre
`tests/integration/test_errores_y_seguridad.py`.
"""

import json
from datetime import date
from uuid import uuid4

import asyncpg
import pytest
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as TimeoutDelPool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from catering.domain import exceptions as excepciones_de_dominio
from catering.domain.exceptions import (
    AnticipacionInsuficienteError,
    CalendarioInactivoError,
    CalendarioNoEncontradoError,
    CalendarioSolapadoError,
    CateringDomainError,
    ContratoAnuladoError,
    DireccionHabitualDuplicadaError,
    DireccionHabitualNoEncontradaError,
    DuracionInvalidaError,
    EntregaNoEncontradaError,
    EntregaNoModificableError,
    FechaFueraDeRangoError,
    FechaFueraDelRangoAdmitidoError,
    FechaInicioIlegibleError,
    FechasInvalidasError,
    IdInvalidoError,
    PacienteSinCalendarioActivoError,
)
from catering.presentation.api.errores import (
    MENSAJE_CONFLICTO_DE_DATOS,
    MENSAJE_ERROR_INTERNO,
    STATUS_POR_CODIGO,
    ErrorHttp,
)
from catering.presentation.api.main import app

# Tabla de traducción: (excepción ya construida, status HTTP, `codigo`).
# Es el contrato público del microservicio frente a sus clientes.
CASOS_DE_DOMINIO = [
    # 400 — la petición viola una regla de negocio
    (AnticipacionInsuficienteError(date(2026, 1, 5), date(2026, 1, 4)), 400, "ANTICIPACION_INSUFICIENTE"),
    (
        FechaFueraDeRangoError(date(2026, 2, 1), date(2026, 1, 1), date(2026, 1, 15)),
        400,
        "FECHA_FUERA_DE_RANGO",
    ),
    (DuracionInvalidaError(20), 400, "DURACION_INVALIDA"),
    (FechasInvalidasError(date(2026, 1, 15), date(2026, 1, 1)), 400, "FECHAS_INVALIDAS"),
    (FechaFueraDelRangoAdmitidoError(date(2100, 1, 1), date(2000, 1, 1), date(2099, 12, 31)), 400, "FECHA_FUERA_DEL_RANGO_ADMITIDO"),
    (FechaInicioIlegibleError("no-es-fecha"), 400, "FECHA_INICIO_ILEGIBLE"),
    (IdInvalidoError("paciente_id"), 400, "ID_INVALIDO"),
    # 400 — el recurso no existe (D2: el 404 queda solo para un path que no existe)
    (CalendarioNoEncontradoError(uuid4()), 400, "CALENDARIO_NO_ENCONTRADO"),
    (EntregaNoEncontradaError(date(2026, 1, 5)), 400, "ENTREGA_NO_ENCONTRADA"),
    (DireccionHabitualNoEncontradaError("gimnasio"), 400, "DIRECCION_HABITUAL_NO_ENCONTRADA"),
    (PacienteSinCalendarioActivoError(uuid4()), 400, "PACIENTE_SIN_CALENDARIO_ACTIVO"),
    # 409 — conflicto con el estado actual del recurso
    (EntregaNoModificableError(date(2026, 1, 5), "SIN_ENTREGA"), 409, "ENTREGA_NO_MODIFICABLE"),
    (CalendarioInactivoError("CANCELADO"), 409, "CALENDARIO_INACTIVO"),
    (DireccionHabitualDuplicadaError("trabajo"), 409, "DIRECCION_HABITUAL_DUPLICADA"),
    (CalendarioSolapadoError(uuid4(), uuid4()), 409, "CALENDARIO_SOLAPADO"),
    (ContratoAnuladoError(uuid4()), 409, "CONTRATO_ANULADO"),
]


def _request() -> Request:
    return Request({"type": "http", "method": "GET", "path": "/calendarios", "headers": []})


def _manejador_para(excepcion: BaseException):
    """Primer manejador registrado en la MRO de la excepción, como lo busca Starlette."""
    for clase in type(excepcion).__mro__:
        if clase in app.exception_handlers:
            return app.exception_handlers[clase]
    raise AssertionError(f"Sin manejador para {type(excepcion).__name__}")


async def _responder(excepcion: BaseException) -> tuple[int, dict, dict]:
    respuesta = await _manejador_para(excepcion)(_request(), excepcion)
    return respuesta.status_code, json.loads(respuesta.body), dict(respuesta.headers)


# ---------------------------------------------------------------------------
# Errores de dominio
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("excepcion", "status_esperado", "codigo_esperado"),
    CASOS_DE_DOMINIO,
    ids=[codigo for _, _, codigo in CASOS_DE_DOMINIO],
)
async def test_cada_error_de_dominio_se_traduce_al_status_y_codigo_esperados(
    excepcion, status_esperado, codigo_esperado
):
    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == status_esperado
    assert cuerpo == {"codigo": codigo_esperado, "mensaje": str(excepcion)}


def test_toda_excepcion_de_dominio_exportada_figura_en_la_tabla_de_status():
    """Red de seguridad: una excepción nueva debe decidir su status a conciencia."""
    # Arrange
    declaradas = {
        getattr(excepciones_de_dominio, nombre) for nombre in excepciones_de_dominio.__all__
    } - {CateringDomainError}

    # Act
    sin_status = sorted(e.__name__ for e in declaradas if e.codigo not in STATUS_POR_CODIGO)

    # Assert
    assert not sin_status, f"Sin status HTTP en STATUS_POR_CODIGO: {sin_status}"


def test_los_casos_probados_cubren_toda_la_tabla_de_status():
    # Arrange
    probados = {codigo for _, _, codigo in CASOS_DE_DOMINIO}

    # Act / Assert
    assert probados == set(STATUS_POR_CODIGO)


async def test_un_error_de_dominio_sin_entrada_en_la_tabla_responde_400():
    # Arrange
    class ReglaNueva(CateringDomainError):
        codigo = "REGLA_NUEVA"

    # Act
    status, cuerpo, _ = await _responder(ReglaNueva("Regla incumplida"))

    # Assert
    assert status == 400
    assert cuerpo == {"codigo": "REGLA_NUEVA", "mensaje": "Regla incumplida"}


# ---------------------------------------------------------------------------
# Errores de la petición
# ---------------------------------------------------------------------------

async def test_la_validacion_de_la_peticion_responde_400_y_nunca_422():
    # Arrange
    excepcion = RequestValidationError(
        [{"loc": ("body", "paciente_id"), "msg": "Field required", "type": "missing"}]
    )

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert — D2.1: el campo en camelCase y sin el texto de Pydantic
    assert status == 400
    assert cuerpo == {
        "codigo": "SOLICITUD_INVALIDA",
        "mensaje": "El campo 'pacienteId' no tiene un valor válido.",
    }


async def test_la_validacion_sin_campo_usa_el_mensaje_general_de_solicitud_invalida():
    # Arrange — p. ej. un cuerpo que no es JSON
    excepcion = RequestValidationError(
        [{"loc": ("body", 1), "msg": "JSON decode error", "type": "json_invalid"}]
    )

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 400
    assert cuerpo == {"codigo": "SOLICITUD_INVALIDA", "mensaje": "La solicitud no es válida."}


@pytest.mark.parametrize("origen", ["path", "query"])
async def test_un_id_mal_formado_en_la_ruta_o_la_query_responde_400_id_invalido(origen):
    # Arrange
    excepcion = RequestValidationError(
        [{"loc": (origen, "calendario_id"), "msg": "Input should be a valid UUID", "type": "uuid_parsing"}]
    )

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 400
    assert cuerpo == {
        "codigo": "ID_INVALIDO",
        "mensaje": "El identificador 'calendarioId' no tiene un formato válido.",
    }


async def test_un_value_error_de_un_value_object_responde_400_valor_invalido_sin_su_texto():
    # Act
    status, cuerpo, _ = await _responder(ValueError("La dirección no puede estar vacía."))

    # Assert
    assert status == 400
    assert cuerpo == {"codigo": "VALOR_INVALIDO", "mensaje": "Un valor de la solicitud no es válido."}


@pytest.mark.parametrize(
    "excepcion",
    [
        RequestValidationError([{"loc": ("body", "paciente_id"), "msg": "Field required", "type": "missing"}]),
        ValueError("La dirección no puede estar vacía."),
    ],
    ids=["validacion", "valor_invalido"],
)
async def test_un_error_de_la_solicitud_deja_su_detalle_en_el_log_y_no_en_la_respuesta(excepcion, caplog):
    # Arrange
    caplog.set_level("INFO")

    # Act
    await _responder(excepcion)

    # Assert — D2.1: el detalle no viaja al cliente, pero queda para diagnosticar
    registros = [r for r in caplog.records if r.name.endswith("errores")]
    assert len(registros) == 1
    assert registros[0].levelname == "INFO"
    assert "/calendarios" in registros[0].getMessage()


@pytest.mark.parametrize(
    ("status", "codigo"),
    [(404, "RECURSO_NO_ENCONTRADO"), (405, "METODO_NO_PERMITIDO"), (401, "NO_AUTENTICADO"),
     (403, "ACCESO_DENEGADO"), (413, "SOLICITUD_DEMASIADO_GRANDE"),
     (415, "TIPO_DE_CONTENIDO_NO_SOPORTADO")],
)
async def test_un_http_exception_sin_codigo_usa_el_codigo_de_su_status(status, codigo):
    # Arrange — así llegan la ruta inexistente (404) y el método no permitido (405)
    excepcion = StarletteHTTPException(status_code=status, detail="Not Found")

    # Act
    status_obtenido, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status_obtenido == status
    assert cuerpo["codigo"] == codigo
    assert cuerpo["mensaje"] != "Not Found"


async def test_un_error_http_con_codigo_conserva_codigo_mensaje_y_cabeceras():
    # Arrange
    excepcion = ErrorHttp(401, "NO_AUTENTICADO", "Token inválido", {"WWW-Authenticate": "Bearer"})

    # Act
    status, cuerpo, cabeceras = await _responder(excepcion)

    # Assert
    assert status == 401
    assert cuerpo == {"codigo": "NO_AUTENTICADO", "mensaje": "Token inválido"}
    assert cabeceras["www-authenticate"] == "Bearer"


# ---------------------------------------------------------------------------
# Base de datos: conflicto (409) o no disponible (503)
# ---------------------------------------------------------------------------

async def test_una_violacion_de_integridad_responde_409_conflicto_de_datos():
    # Arrange
    excepcion = IntegrityError("INSERT ...", {}, Exception("duplicate key value"))

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 409
    assert cuerpo["codigo"] == "CONFLICTO_DE_DATOS"
    assert "duplicate key" not in cuerpo["mensaje"]


class _ViolacionDeRestriccion(Exception):
    """Error de asyncpg (p. ej. `UniqueViolationError`): trae el nombre de la restricción."""

    def __init__(self, restriccion: str) -> None:
        super().__init__(f'duplicate key value violates unique constraint "{restriccion}"')
        self.constraint_name = restriccion


def _violacion_de(restriccion: str) -> IntegrityError:
    """`IntegrityError` como la arma SQLAlchemy sobre asyncpg: el error adaptado trae el
    `sqlstate` y su `__cause__` es el error de asyncpg con `constraint_name`."""
    adaptado = _ErrorDelDriver("23505")
    adaptado.__cause__ = _ViolacionDeRestriccion(restriccion)
    return IntegrityError("INSERT ...", {}, adaptado)


@pytest.mark.parametrize(
    ("restriccion", "cuerpo_esperado"),
    [
        (
            "uq_calendarios_paciente_activo",
            {"codigo": "CALENDARIO_SOLAPADO", "mensaje": "El paciente ya tiene un calendario activo."},
        ),
        (
            "uq_direcciones_calendario_nombre",
            {
                "codigo": "DIRECCION_HABITUAL_DUPLICADA",
                "mensaje": "Ya existe una dirección habitual con ese nombre en el calendario.",
            },
        ),
    ],
    ids=["I-C3", "direccion-habitual-duplicada"],
)
async def test_una_violacion_de_un_indice_de_negocio_responde_409_con_el_codigo_de_su_regla(
    restriccion, cuerpo_esperado
):
    # Arrange — INC-34: la carrera que el dominio no ve la frena el índice; el cliente recibe
    # el mismo código que daría la regla de negocio (REGLAS-MINIMAS §2.2).
    excepcion = _violacion_de(restriccion)

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 409
    assert cuerpo == cuerpo_esperado


async def test_una_violacion_de_una_restriccion_sin_codigo_de_negocio_responde_conflicto_de_datos():
    # Arrange — un índice sin regla de negocio propia sigue siendo el genérico (INC-34)
    excepcion = _violacion_de("uq_calendarios_contrato_id")

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 409
    assert cuerpo == {"codigo": "CONFLICTO_DE_DATOS", "mensaje": MENSAJE_CONFLICTO_DE_DATOS}


async def test_un_dato_que_la_base_rechaza_responde_400_dato_fuera_de_rango():
    # Arrange — p. ej. un texto más largo que la columna o con un carácter NUL
    excepcion = DataError("INSERT ...", {}, Exception("value too long for type character varying(500)"))

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 400
    assert cuerpo == {
        "codigo": "DATO_FUERA_DE_RANGO",
        "mensaje": "Un valor de la solicitud excede la longitud o el rango permitido.",
    }


@pytest.mark.parametrize(
    ("excepcion", "status_esperado", "cuerpo_esperado"),
    [
        (
            RuntimeError("bug"),
            500,
            {"codigo": "ERROR_INTERNO",
             "mensaje": "Ocurrió un error interno. Intente nuevamente o contacte al administrador."},
        ),
        (
            OSError("red inalcanzable"),
            503,
            {"codigo": "SERVICIO_NO_DISPONIBLE",
             "mensaje": "El servicio no está disponible en este momento. Intente nuevamente en unos segundos."},
        ),
        (
            IntegrityError("INSERT ...", {}, Exception("duplicate key value")),
            409,
            {"codigo": "CONFLICTO_DE_DATOS", "mensaje": "La operación entra en conflicto con datos existentes."},
        ),
        (
            StarletteHTTPException(status_code=401),
            401,
            {"codigo": "NO_AUTENTICADO", "mensaje": "Se requiere un token válido emitido por el API Gateway."},
        ),
        (
            StarletteHTTPException(status_code=413),
            413,
            {"codigo": "SOLICITUD_DEMASIADO_GRANDE", "mensaje": "La solicitud supera el tamaño máximo permitido."},
        ),
        (
            StarletteHTTPException(status_code=415),
            415,
            {"codigo": "TIPO_DE_CONTENIDO_NO_SOPORTADO",
             "mensaje": "El tipo de contenido de la solicitud no está soportado."},
        ),
    ],
    ids=["500", "503", "409", "401", "413", "415"],
)
async def test_los_errores_genericos_usan_el_codigo_y_mensaje_del_catalogo_comun(
    excepcion, status_esperado, cuerpo_esperado
):
    # Act — REGLAS-MINIMAS §2.2 (D2.1): idénticos en todos los servicios
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == status_esperado
    assert cuerpo == cuerpo_esperado


@pytest.mark.parametrize(
    "excepcion",
    [
        OperationalError("SELECT 1", {}, Exception("connection refused")),
        InterfaceError("SELECT 1", {}, Exception("connection is closed")),
        DBAPIError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True),
        TimeoutDelPool("QueuePool limit reached"),
        ConnectionRefusedError(10061, "conexión rechazada"),
        OSError("red inalcanzable"),
        TimeoutError("tiempo agotado"),
        asyncpg.exceptions.ConnectionDoesNotExistError("connection was closed"),
        asyncpg.exceptions.CannotConnectNowError("the database system is starting up"),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_una_base_inalcanzable_responde_503_servicio_no_disponible(excepcion):
    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 503
    assert cuerpo["codigo"] == "SERVICIO_NO_DISPONIBLE"
    assert str(excepcion) not in cuerpo["mensaje"]


class _ErrorDelDriver(Exception):
    """Error del driver tal como lo adapta SQLAlchemy para asyncpg: trae `sqlstate`."""

    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"sqlstate {sqlstate}")
        self.sqlstate = sqlstate


@pytest.mark.parametrize(
    ("sqlstate", "status_esperado", "codigo_esperado"),
    [
        ("22001", 400, "DATO_FUERA_DE_RANGO"),  # valor demasiado largo para la columna
        ("22P05", 400, "DATO_FUERA_DE_RANGO"),  # carácter no traducible (NUL)
        ("23505", 409, "CONFLICTO_DE_DATOS"),  # clave única duplicada
        ("08006", 503, "SERVICIO_NO_DISPONIBLE"),  # conexión perdida
        ("57P01", 503, "SERVICIO_NO_DISPONIBLE"),  # el servidor se está apagando
    ],
)
async def test_un_dbapi_error_generico_se_clasifica_por_su_sqlstate(
    sqlstate, status_esperado, codigo_esperado
):
    # Arrange — el adaptador de asyncpg no siempre usa la subclase (DataError, IntegrityError…)
    excepcion = DBAPIError("INSERT ...", {}, _ErrorDelDriver(sqlstate))

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == status_esperado
    assert cuerpo["codigo"] == codigo_esperado


async def test_un_dbapi_error_que_no_es_de_conexion_responde_500_residual():
    # Arrange — p. ej. un SQL mal escrito: es un bug del servidor, no una caída
    excepcion = DBAPIError("SELEC 1", {}, Exception("syntax error"))

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 500
    assert cuerpo == {"codigo": "ERROR_INTERNO", "mensaje": MENSAJE_ERROR_INTERNO}


# ---------------------------------------------------------------------------
# Residual: 500 con mensaje fijo
# ---------------------------------------------------------------------------

async def test_una_excepcion_inesperada_responde_500_con_mensaje_fijo_sin_detalles():
    # Arrange
    excepcion = RuntimeError("password=secreto en la cadena de conexión")

    # Act
    status, cuerpo, _ = await _responder(excepcion)

    # Assert
    assert status == 500
    assert cuerpo == {"codigo": "ERROR_INTERNO", "mensaje": MENSAJE_ERROR_INTERNO}
    assert "secreto" not in MENSAJE_ERROR_INTERNO


def test_la_app_registra_el_manejador_residual_sobre_exception():
    # Act / Assert — Starlette solo instala el residual si la clave es `Exception`
    assert Exception in app.exception_handlers
