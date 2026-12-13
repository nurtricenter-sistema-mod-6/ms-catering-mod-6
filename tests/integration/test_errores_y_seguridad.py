"""Pruebas de integración del pipeline de errores (D2), la autenticación (S2), la
pertenencia por `paciente_id` (S4) y el reloj del negocio (D7).

Todo pasa por la app FastAPI real sobre PostgreSQL, con el cliente de
`conftest.py`: autenticación activada y token de `admin` por defecto. Cada test
que necesita otro usuario manda su propio token con `emitir_token`.

- **Ningún 500 por entrada del cliente**: un catálogo de peticiones malformadas
  debe responder 4xx con el cuerpo `{codigo, mensaje}`.
- **Seguridad**: 401 sin token, 403 por rol, 403 de paciente sin `paciente_id` o
  sobre un calendario ajeno, y 200 sobre el propio.
- **503 y 500 residual**: una base inalcanzable de verdad (puerto cerrado) y una
  app de prueba con una ruta que falla, para comprobar que FastAPI enruta la
  excepción hasta el manejador residual.
"""

from datetime import datetime, timezone
from uuid import uuid4

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from catering.application.reloj import Reloj
from catering.infrastructure.persistence import get_db_session
from catering.presentation.api.documentacion import opciones_de_documentacion
from catering.presentation.api.errores import MENSAJE_ERROR_INTERNO, registrar_manejadores_de_errores
from catering.presentation.api.main import app
from catering.presentation.api.routers.calendarios import _get_reloj
from catering.presentation.api.routers.health import url_del_broker
from tests.integration.conftest import cabecera, emitir_token
from tests.integration.test_calendarios_api_flujo_correcto import (
    DIRECCION_TRABAJO,
    cuerpo_calendario,
    entrega_del,
)

pytestmark = pytest.mark.integration

URL_BASE_INALCANZABLE = "postgresql+asyncpg://postgres:password@127.0.0.1:1/db_catering"


async def _crear_calendario(cliente, paciente_id: str | None = None, **cambios) -> tuple[str, str]:
    """Crea (como admin) un calendario 2099 de 15 días; devuelve (calendario_id, paciente_id)."""
    paciente_id = paciente_id or str(uuid4())
    respuesta = await cliente.post("/calendarios", json=cuerpo_calendario(paciente_id, **cambios))
    assert respuesta.status_code == 200
    return respuesta.json()["id"], paciente_id


def _token_paciente(paciente_id: str) -> dict[str, str]:
    return cabecera(emitir_token("paciente", paciente_id=paciente_id))


def _assert_cuerpo_de_error(respuesta, status: int, codigo: str) -> None:
    assert respuesta.status_code == status, respuesta.text
    assert respuesta.json()["codigo"] == codigo
    assert set(respuesta.json()) == {"codigo", "mensaje"}
    assert respuesta.json()["mensaje"]


# ---------------------------------------------------------------------------
# D2 — ninguna entrada realista del cliente produce un 500
# ---------------------------------------------------------------------------

def _peticiones_malformadas(calendario_id: str) -> list[tuple[str, str, dict, int, str]]:
    """(método, ruta, kwargs de httpx, status esperado, codigo esperado).

    Los textos más largos que su columna o con un carácter NUL los rechaza PostgreSQL
    (SQLSTATE clase 22): también son 400, nunca 500.
    """
    entrega = f"/calendarios/{calendario_id}/entregas/2099-01-05"
    largo = "x" * 600  # más que la columna `direccion` (500)
    return [
        ("GET", "/calendarios/no-es-uuid", {}, 400, "ID_INVALIDO"),
        ("GET", "/calendarios/paciente/123", {}, 400, "ID_INVALIDO"),
        ("GET", "/calendarios/entregas/fecha/2099-13-45", {}, 400, "SOLICITUD_INVALIDA"),
        ("GET", "/calendarios/verificar-modificacion", {}, 400, "SOLICITUD_INVALIDA"),
        (
            "GET",
            "/calendarios/verificar-modificacion",
            {"params": {"fecha_entrega": "mañana"}},
            400,
            "SOLICITUD_INVALIDA",
        ),
        ("POST", "/calendarios", {}, 400, "SOLICITUD_INVALIDA"),
        (
            "POST",
            "/calendarios",
            {"content": b"{", "headers": {"Content-Type": "application/json"}},
            400,
            "SOLICITUD_INVALIDA",
        ),
        ("POST", "/calendarios", {"json": []}, 400, "SOLICITUD_INVALIDA"),
        (
            "POST",
            "/calendarios",
            {"json": {**cuerpo_calendario("123"), "fechaInicio": "mañana"}},
            400,
            "SOLICITUD_INVALIDA",
        ),
        (
            "POST",
            "/calendarios",
            {"json": cuerpo_calendario(str(uuid4()), fecha_inicio="2099-01-15", fecha_fin="2099-01-01")},
            400,
            "FECHAS_INVALIDAS",
        ),
        (
            "POST",
            "/calendarios",
            {"json": cuerpo_calendario("00000000-0000-0000-0000-000000000000")},
            400,
            "ID_INVALIDO",
        ),
        (
            "POST",
            "/calendarios",
            {"json": cuerpo_calendario(str(uuid4()), fecha_inicio="2100-01-01", fecha_fin="2100-01-15")},
            400,
            "FECHA_FUERA_DEL_RANGO_ADMITIDO",
        ),
        (
            "POST",
            "/calendarios",
            {"json": {**cuerpo_calendario(str(uuid4())), "direccionInicial": {"direccion": ""}}},
            400,
            "VALOR_INVALIDO",
        ),
        (
            "POST",
            "/calendarios",
            {"json": {**cuerpo_calendario(str(uuid4())), "direccionInicial": {"direccion": largo}}},
            400,
            "DATO_FUERA_DE_RANGO",
        ),
        (
            "POST",
            "/calendarios",
            {"json": {**cuerpo_calendario(str(uuid4())), "direccionInicial": {"direccion": "a\u0000b"}}},
            400,
            "DATO_FUERA_DE_RANGO",
        ),
        ("PATCH", f"/calendarios/{calendario_id}/entregas/no-fecha/direccion",
         {"json": {"nuevaDireccion": DIRECCION_TRABAJO}}, 400, "SOLICITUD_INVALIDA"),
        ("PATCH", f"{entrega}/direccion", {"json": {}}, 400, "SOLICITUD_INVALIDA"),
        ("PATCH", f"{entrega}/direccion", {"json": {"nuevaDireccion": {"direccion": " "}}},
         400, "VALOR_INVALIDO"),
        ("PATCH", f"{entrega}/sin-entrega", {"json": {"motivo": 123}}, 400, "SOLICITUD_INVALIDA"),
        ("PATCH", f"{entrega}/direccion-habitual", {"json": {"nombreDireccion": None}},
         400, "SOLICITUD_INVALIDA"),
        ("POST", f"/calendarios/{calendario_id}/direcciones", {"json": {"nombre": "casa"}},
         400, "SOLICITUD_INVALIDA"),
        ("POST", f"/calendarios/{calendario_id}/direcciones",
         {"json": {"nombre": "x" * 150, "direccion": DIRECCION_TRABAJO}}, 400, "DATO_FUERA_DE_RANGO"),
        ("DELETE", "/calendarios/no-es-uuid", {}, 400, "ID_INVALIDO"),
        (
            "POST",
            "/calendarios",
            {"content": b"paciente", "headers": {"Content-Type": "text/plain"}},
            415,
            "TIPO_DE_CONTENIDO_NO_SOPORTADO",
        ),
        ("PUT", "/calendarios", {"json": {}}, 405, "METODO_NO_PERMITIDO"),
        ("GET", "/no-existe", {}, 404, "RECURSO_NO_ENCONTRADO"),
        # Sin redirección 307 por la barra final; ese path no existe.
        ("GET", "/calendarios/", {}, 404, "RECURSO_NO_ENCONTRADO"),
    ]


async def test_ninguna_peticion_malformada_del_cliente_devuelve_500(cliente):
    # Arrange
    calendario_id, _ = await _crear_calendario(cliente)
    peticiones = _peticiones_malformadas(calendario_id)

    # Act
    resultados = [
        (metodo, ruta, await cliente.request(metodo, ruta, **kwargs), status, codigo)
        for metodo, ruta, kwargs, status, codigo in peticiones
    ]

    # Assert — se reúnen todos los fallos para verlos de una vez
    fallos = [
        f"{metodo} {ruta}: {respuesta.status_code} {respuesta.text[:120]}"
        for metodo, ruta, respuesta, status, codigo in resultados
        if respuesta.status_code >= 500
        or (
            status is not None
            and (
                respuesta.status_code != status
                or respuesta.json().get("codigo") != codigo
                or set(respuesta.json()) != {"codigo", "mensaje"}
            )
        )
    ]
    assert not fallos, "\n".join(fallos)


async def test_un_valor_que_la_base_rechaza_devuelve_400_y_no_un_200_falso(cliente):
    """El commit ocurre antes de responder: si PostgreSQL rechaza el INSERT, el
    cliente no recibe un 200 de algo que nunca se guardó."""
    # Arrange
    paciente_id = str(uuid4())
    cuerpo = {**cuerpo_calendario(paciente_id), "direccionInicial": {"direccion": "x" * 600}}

    # Act
    respuesta = await cliente.post("/calendarios", json=cuerpo)

    # Assert
    _assert_cuerpo_de_error(respuesta, 400, "DATO_FUERA_DE_RANGO")
    assert (await cliente.get(f"/calendarios/paciente/{paciente_id}")).status_code == 400


async def test_un_error_de_validacion_devuelve_400_y_nunca_422(cliente):
    # Act
    respuesta = await cliente.post("/calendarios", json={})

    # Assert
    _assert_cuerpo_de_error(respuesta, 400, "SOLICITUD_INVALIDA")
    assert "pacienteId" in respuesta.json()["mensaje"]


async def test_un_calendario_inexistente_devuelve_400_con_cuerpo_codigo_y_mensaje(cliente):
    # Act — D2: un id bien formado que no existe es 400; el 404 es solo para un path
    respuesta = await cliente.get(f"/calendarios/{uuid4()}/direcciones")

    # Assert
    _assert_cuerpo_de_error(respuesta, 400, "CALENDARIO_NO_ENCONTRADO")


async def test_un_cuerpo_mayor_que_el_maximo_devuelve_413_sin_llegar_al_endpoint(cliente):
    # Arrange — un megabyte y un poco más
    cuerpo = b"{" + b" " * (1024 * 1024) + b"}"

    # Act
    respuesta = await cliente.post(
        "/calendarios", content=cuerpo, headers={"Content-Type": "application/json"}
    )

    # Assert
    _assert_cuerpo_de_error(respuesta, 413, "SOLICITUD_DEMASIADO_GRANDE")


async def test_un_conflicto_de_estado_devuelve_409_con_cuerpo_codigo_y_mensaje(cliente):
    # Arrange
    calendario_id, _ = await _crear_calendario(cliente)
    await cliente.delete(f"/calendarios/{calendario_id}")

    # Act
    respuesta = await cliente.delete(f"/calendarios/{calendario_id}")

    # Assert
    _assert_cuerpo_de_error(respuesta, 409, "CALENDARIO_INACTIVO")


# ---------------------------------------------------------------------------
# D2.1 — 503 con la base inalcanzable y 500 residual
# ---------------------------------------------------------------------------

async def test_con_la_base_inalcanzable_un_endpoint_devuelve_503_servicio_no_disponible(cliente):
    # Arrange — una base real que no responde (puerto cerrado), no un doble
    motor = create_async_engine(URL_BASE_INALCANZABLE, poolclass=NullPool)
    fabrica = async_sessionmaker(bind=motor, expire_on_commit=False)

    async def _sesion_inalcanzable():
        async with fabrica() as session:
            yield session

    app.dependency_overrides[get_db_session] = _sesion_inalcanzable
    try:
        # Act
        respuesta = await cliente.get(f"/calendarios/{uuid4()}")
        salud = await cliente.get("/health")
    finally:
        await motor.dispose()

    # Assert
    _assert_cuerpo_de_error(respuesta, 503, "SERVICIO_NO_DISPONIBLE")
    assert salud.status_code == 503
    assert salud.json() == {
        "estado": "NO_DISPONIBLE",
        "componentes": [{"nombre": "baseDeDatos", "estado": "NO_DISPONIBLE"}],
    }


# ---------------------------------------------------------------------------
# H2 — /health anónimo con el cuerpo común {estado, componentes}
# ---------------------------------------------------------------------------

async def test_health_sin_token_y_sin_broker_configurado_responde_200_con_la_base(cliente):
    # Arrange — en el host el broker está apagado (RABBITMQ_URL vacío): no hay de qué depender
    app.dependency_overrides[url_del_broker] = lambda: ""
    del cliente.headers["Authorization"]

    # Act
    respuesta = await cliente.get("/health")

    # Assert
    assert respuesta.status_code == 200
    assert respuesta.json() == {
        "estado": "DISPONIBLE",
        "componentes": [{"nombre": "baseDeDatos", "estado": "DISPONIBLE"}],
    }


async def test_health_con_el_broker_inalcanzable_responde_503_y_dice_cual_falla(cliente):
    # Arrange — un broker real que no responde (puerto cerrado), no un doble
    app.dependency_overrides[url_del_broker] = lambda: "amqp://guest:guest@127.0.0.1:1/"

    # Act
    respuesta = await cliente.get("/health")

    # Assert
    assert respuesta.status_code == 503
    assert respuesta.json() == {
        "estado": "NO_DISPONIBLE",
        "componentes": [
            {"nombre": "baseDeDatos", "estado": "DISPONIBLE"},
            {"nombre": "broker", "estado": "NO_DISPONIBLE"},
        ],
    }


async def test_una_excepcion_no_controlada_devuelve_500_con_mensaje_fijo_y_sin_detalles():
    # Arrange — app de prueba con el mismo pipeline y una ruta que falla
    app_de_prueba = FastAPI()
    registrar_manejadores_de_errores(app_de_prueba)

    @app_de_prueba.get("/falla")
    async def _falla():
        raise RuntimeError("password=secreto")

    transporte = ASGITransport(app=app_de_prueba, raise_app_exceptions=False)

    # Act
    async with AsyncClient(transport=transporte, base_url="http://test") as cliente_de_prueba:
        respuesta = await cliente_de_prueba.get("/falla")

    # Assert
    _assert_cuerpo_de_error(respuesta, 500, "ERROR_INTERNO")
    assert respuesta.json()["mensaje"] == MENSAJE_ERROR_INTERNO
    assert "secreto" not in respuesta.text


# ---------------------------------------------------------------------------
# R-10 — sin documentación anónima fuera de development
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ruta", ["/docs", "/redoc", "/openapi.json"])
async def test_fuera_de_development_la_documentacion_responde_404_con_codigo_y_mensaje(ruta):
    # Arrange — app con las opciones que usa main.py cuando APP_ENV=docker
    app_de_prueba = FastAPI(**opciones_de_documentacion("docker"))
    registrar_manejadores_de_errores(app_de_prueba)
    transporte = ASGITransport(app=app_de_prueba)

    # Act
    async with AsyncClient(transport=transporte, base_url="http://test") as cliente_de_prueba:
        respuesta = await cliente_de_prueba.get(ruta)

    # Assert
    _assert_cuerpo_de_error(respuesta, 404, "RECURSO_NO_ENCONTRADO")


# ---------------------------------------------------------------------------
# S2 — autenticación activada por defecto
# ---------------------------------------------------------------------------

async def test_una_llamada_directa_sin_token_devuelve_401_no_autenticado(cliente):
    # Arrange
    del cliente.headers["Authorization"]

    # Act
    respuesta = await cliente.get("/calendarios")

    # Assert
    _assert_cuerpo_de_error(respuesta, 401, "NO_AUTENTICADO")
    assert respuesta.headers["WWW-Authenticate"] == "Bearer"


async def test_un_token_firmado_con_otro_secreto_devuelve_401(cliente):
    # Arrange
    falso = jwt.encode({"sub": "x", "rol": "admin"}, "otro-secreto-de-al-menos-32-bytes!!", "HS256")

    # Act
    respuesta = await cliente.get("/calendarios", headers=cabecera(falso))

    # Assert
    _assert_cuerpo_de_error(respuesta, 401, "NO_AUTENTICADO")


async def test_un_rol_sin_permiso_de_escritura_devuelve_403_acceso_denegado(cliente):
    # Act
    respuesta = await cliente.post(
        "/calendarios",
        json=cuerpo_calendario(str(uuid4())),
        headers=cabecera(emitir_token("nutricionista")),
    )

    # Assert
    _assert_cuerpo_de_error(respuesta, 403, "ACCESO_DENEGADO")


async def test_un_paciente_en_un_listado_global_devuelve_403_acceso_denegado(cliente):
    # Act
    respuesta = await cliente.get("/calendarios", headers=_token_paciente(str(uuid4())))

    # Assert
    _assert_cuerpo_de_error(respuesta, 403, "ACCESO_DENEGADO")


# ---------------------------------------------------------------------------
# S4 — pertenencia por el claim `paciente_id`
# ---------------------------------------------------------------------------

async def test_un_paciente_sin_claim_paciente_id_devuelve_403(cliente):
    # Arrange
    calendario_id, _ = await _crear_calendario(cliente)

    # Act
    respuesta = await cliente.get(
        f"/calendarios/{calendario_id}", headers=cabecera(emitir_token("paciente"))
    )

    # Assert
    _assert_cuerpo_de_error(respuesta, 403, "ACCESO_DENEGADO")


async def test_un_paciente_sin_claim_sobre_un_calendario_inexistente_devuelve_403_antes_que_400(
    cliente,
):
    # Act — el token se rechaza antes de cargar nada: no revela si el calendario existe
    respuesta = await cliente.get(
        f"/calendarios/{uuid4()}", headers=cabecera(emitir_token("paciente"))
    )

    # Assert
    _assert_cuerpo_de_error(respuesta, 403, "ACCESO_DENEGADO")


def _peticiones_sobre_un_calendario(calendario_id: str) -> list[tuple[str, str, dict]]:
    base = f"/calendarios/{calendario_id}"
    return [
        ("GET", base, {}),
        ("GET", f"{base}/entregas", {}),
        ("GET", f"{base}/direcciones", {}),
        ("PATCH", f"{base}/entregas/2099-01-05/direccion", {"json": {"nuevaDireccion": DIRECCION_TRABAJO}}),
        ("PATCH", f"{base}/entregas/2099-01-05/sin-entrega", {"json": {}}),
        ("PATCH", f"{base}/entregas/2099-01-05/direccion-habitual", {"json": {"nombreDireccion": "trabajo"}}),
        ("POST", f"{base}/direcciones", {"json": {"nombre": "gimnasio", "direccion": DIRECCION_TRABAJO}}),
    ]


async def test_un_paciente_sobre_el_calendario_de_otro_devuelve_403_y_no_lo_modifica(cliente):
    # Arrange
    calendario_id, _ = await _crear_calendario(cliente)
    await cliente.post(
        f"/calendarios/{calendario_id}/direcciones",
        json={"nombre": "trabajo", "direccion": DIRECCION_TRABAJO},
    )
    ajeno = _token_paciente(str(uuid4()))

    # Act
    respuestas = [
        (metodo, ruta, await cliente.request(metodo, ruta, headers=ajeno, **kwargs))
        for metodo, ruta, kwargs in _peticiones_sobre_un_calendario(calendario_id)
    ]

    # Assert
    fallos = [
        f"{metodo} {ruta}: {r.status_code} {r.text[:120]}"
        for metodo, ruta, r in respuestas
        if r.status_code != 403 or r.json().get("codigo") != "ACCESO_DENEGADO"
    ]
    assert not fallos, "\n".join(fallos)
    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2099-01-05")["estado"] == "PROGRAMADA"
    assert entrega_del(calendario, "2099-01-05")["direccion"] == "Av. Banzer 123"
    assert [d["nombre"] for d in calendario["direccionesHabituales"]] == ["trabajo"]


async def test_un_paciente_que_pide_el_calendario_de_otro_paciente_devuelve_403(cliente):
    # Arrange
    _, otro_paciente = await _crear_calendario(cliente)

    # Act
    respuesta = await cliente.get(
        f"/calendarios/paciente/{otro_paciente}", headers=_token_paciente(str(uuid4()))
    )

    # Assert
    _assert_cuerpo_de_error(respuesta, 403, "ACCESO_DENEGADO")


async def test_un_paciente_sobre_un_calendario_inexistente_devuelve_400(cliente):
    # Act — primero se carga (400) y después se comprueba la pertenencia
    respuesta = await cliente.patch(
        f"/calendarios/{uuid4()}/entregas/2099-01-05/sin-entrega",
        json={},
        headers=_token_paciente(str(uuid4())),
    )

    # Assert
    _assert_cuerpo_de_error(respuesta, 400, "CALENDARIO_NO_ENCONTRADO")


async def test_un_paciente_sobre_su_propio_calendario_lee_y_modifica_con_exito(cliente):
    # Arrange
    calendario_id, paciente_id = await _crear_calendario(cliente)
    propio = _token_paciente(paciente_id)
    base = f"/calendarios/{calendario_id}"

    # Act
    lectura = await cliente.get(base, headers=propio)
    por_paciente = await cliente.get(f"/calendarios/paciente/{paciente_id}", headers=propio)
    entregas = await cliente.get(f"{base}/entregas", headers=propio)
    registro = await cliente.post(
        f"{base}/direcciones",
        json={"nombre": "trabajo", "direccion": DIRECCION_TRABAJO},
        headers=propio,
    )
    direcciones = await cliente.get(f"{base}/direcciones", headers=propio)
    sin_entrega = await cliente.patch(f"{base}/entregas/2099-01-05/sin-entrega", json={}, headers=propio)
    cambio = await cliente.patch(
        f"{base}/entregas/2099-01-06/direccion",
        json={"nuevaDireccion": DIRECCION_TRABAJO},
        headers=propio,
    )
    habitual = await cliente.patch(
        f"{base}/entregas/2099-01-07/direccion-habitual",
        json={"nombreDireccion": "trabajo"},
        headers=propio,
    )

    # Assert
    assert [lectura.status_code, por_paciente.status_code, entregas.status_code] == [200, 200, 200]
    assert [registro.status_code, direcciones.status_code] == [200, 200]
    assert [sin_entrega.status_code, cambio.status_code, habitual.status_code] == [200, 200, 200]
    calendario = (await cliente.get(base)).json()
    assert entrega_del(calendario, "2099-01-05")["estado"] == "SIN_ENTREGA"
    assert entrega_del(calendario, "2099-01-06")["direccion"] == DIRECCION_TRABAJO["direccion"]
    assert entrega_del(calendario, "2099-01-07")["direccion"] == DIRECCION_TRABAJO["direccion"]


async def test_un_nutricionista_lee_el_calendario_de_cualquier_paciente(cliente):
    # Arrange
    calendario_id, _ = await _crear_calendario(cliente)

    # Act
    respuesta = await cliente.get(
        f"/calendarios/{calendario_id}", headers=cabecera(emitir_token("nutricionista"))
    )

    # Assert
    assert respuesta.status_code == 200
    assert respuesta.json()["id"] == calendario_id


# ---------------------------------------------------------------------------
# D7 — el "hoy" de la regla de 2 días es el de America/La_Paz
# ---------------------------------------------------------------------------

class RelojFijo(Reloj):
    """Reloj real del puerto con un instante fijo: no es un doble, es otra implementación."""

    def __init__(self, instante: datetime) -> None:
        self._instante = instante

    def ahora(self) -> datetime:
        return self._instante


async def test_la_regla_de_dos_dias_usa_la_fecha_de_la_paz_y_no_la_de_utc(cliente):
    # Arrange — 02:00 UTC del 3 de enero son las 22:00 del 2 de enero en La Paz
    calendario_id, _ = await _crear_calendario(cliente)
    app.dependency_overrides[_get_reloj] = lambda: RelojFijo(
        datetime(2099, 1, 3, 2, 0, tzinfo=timezone.utc)
    )
    base = f"/calendarios/{calendario_id}/entregas"

    # Act — con "hoy" = 2 de enero, el 4 tiene justo 2 días; con el 3 (UTC) no los tendría
    permitido = await cliente.patch(f"{base}/2099-01-04/sin-entrega", json={})
    rechazado = await cliente.patch(f"{base}/2099-01-03/sin-entrega", json={})

    # Assert
    assert permitido.status_code == 200
    _assert_cuerpo_de_error(rechazado, 400, "ANTICIPACION_INSUFICIENTE")
