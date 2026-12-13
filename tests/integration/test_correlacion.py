"""Integración del `X-Correlation-Id` de punta a punta (H3) contra PostgreSQL real.

- HTTP: la app real devuelve el id (eco, generado o reemplazado), también en los errores.
- Outbox: la fila guarda el id del contexto de la petición, del mensaje consumido o del job;
  sin contexto, uno nuevo.

Aislamiento: el de `conftest.py` (transacción externa que se revierte; base no vacía).
"""
import json
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from catering.application.reloj import Reloj
from catering.domain.model.eventos import CalendarioRechazado
from catering.infrastructure.correlacion import establecer, es_valido
from catering.infrastructure.messaging.consumidor import ConsumidorEventos
from catering.infrastructure.messaging.manejadores import MANEJADORES
from catering.infrastructure.persistence.calendario_repository_impl import (
    CalendarioEntregaRepositoryImpl,
)
from catering.infrastructure.persistence.orm_models import OutboxORM
from catering.infrastructure.tareas.corte_entregas import TareaCorteEntregas
from catering.presentation.api.correlacion import CorrelacionDeSolicitud
from catering.presentation.api.errores import registrar_manejadores_de_errores
from tests.integration.test_calendarios_api_flujo_correcto import cuerpo_calendario

pytestmark = pytest.mark.integration

CABECERA = "X-Correlation-Id"
LA_PAZ = timezone(timedelta(hours=-4))


class _RelojFijo(Reloj):
    def __init__(self, ahora: datetime) -> None:
        self.instante = ahora

    def ahora(self) -> datetime:
        return self.instante


async def _outbox_con(fabrica_sesion, routing_key: str, campo: str, valor: str) -> OutboxORM:
    async with fabrica_sesion() as session:
        filas = (await session.execute(select(OutboxORM).where(OutboxORM.routing_key == routing_key))).scalars()
        [fila] = [f for f in filas if f.payload.get(campo) == valor]
        return fila


def _servicio_contratado(contrato_id, paciente_id) -> bytes:
    return json.dumps({
        "contratoId": str(contrato_id),
        "pacienteId": str(paciente_id),
        "tipoServicio": "CATERING",
        "duracionDias": 15,
        "fechaInicio": "2099-01-01T00:00:00",
    }).encode()


def _consumidor(fabrica_sesion) -> ConsumidorEventos:
    return ConsumidorEventos(fabrica_sesion, "amqp://sin-broker", "nurtricenter.events", "c", MANEJADORES)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

async def test_una_peticion_con_id_valido_lo_recibe_de_vuelta(cliente):
    # Act
    respuesta = await cliente.get("/calendarios", headers={CABECERA: "pedido-123"})

    # Assert
    assert respuesta.status_code == 200
    assert respuesta.headers[CABECERA] == "pedido-123"


async def test_una_peticion_sin_id_recibe_uno_generado_valido(cliente):
    # Act
    respuesta = await cliente.get("/calendarios")

    # Assert
    assert es_valido(respuesta.headers.get(CABECERA))


@pytest.mark.parametrize("invalido", ["con espacios", "A" * 65])
async def test_una_peticion_con_id_invalido_recibe_uno_nuevo(cliente, invalido):
    # Act
    respuesta = await cliente.get("/calendarios", headers={CABECERA: invalido})

    # Assert
    devuelto = respuesta.headers.get(CABECERA)
    assert devuelto != invalido
    assert es_valido(devuelto)


async def test_un_401_sin_token_tambien_trae_el_id(cliente):
    # Act
    respuesta = await cliente.get("/calendarios", headers={"Authorization": "", CABECERA: "id-401"})

    # Assert
    assert respuesta.status_code == 401
    assert respuesta.headers[CABECERA] == "id-401"


async def test_un_404_de_path_inexistente_tambien_trae_el_id(cliente):
    # Act
    respuesta = await cliente.get("/no-existe", headers={CABECERA: "id-404"})

    # Assert
    assert respuesta.status_code == 404
    assert respuesta.headers[CABECERA] == "id-404"


async def test_un_413_del_limite_de_tamano_tambien_trae_el_id(cliente):
    # Act
    respuesta = await cliente.post(
        "/calendarios",
        content=b"{" + b" " * (2 * 1024 * 1024) + b"}",
        headers={"Content-Type": "application/json", CABECERA: "id-413"},
    )

    # Assert
    assert respuesta.status_code == 413
    assert respuesta.headers[CABECERA] == "id-413"


async def test_un_500_no_controlado_tambien_trae_el_id():
    # Arrange — app de prueba con el mismo pipeline de errores y el middleware real
    app_de_prueba = FastAPI()
    registrar_manejadores_de_errores(app_de_prueba)
    app_de_prueba.add_middleware(CorrelacionDeSolicitud)

    @app_de_prueba.get("/falla")
    async def _falla():
        raise RuntimeError("bug")

    transporte = ASGITransport(app=app_de_prueba, raise_app_exceptions=False)

    # Act
    async with AsyncClient(transport=transporte, base_url="http://test") as cliente_de_prueba:
        respuesta = await cliente_de_prueba.get("/falla", headers={CABECERA: "id-500"})

    # Assert
    assert respuesta.status_code == 500
    assert respuesta.json()["codigo"] == "ERROR_INTERNO"
    assert respuesta.headers[CABECERA] == "id-500"


# ---------------------------------------------------------------------------
# Outbox
# ---------------------------------------------------------------------------

async def test_un_evento_de_una_peticion_guarda_su_id_en_el_outbox(cliente, fabrica_sesion):
    # Arrange
    paciente_id = str(uuid4())

    # Act
    respuesta = await cliente.post(
        "/calendarios", json=cuerpo_calendario(paciente_id), headers={CABECERA: "pedido-http"}
    )

    # Assert
    assert respuesta.status_code == 200
    fila = await _outbox_con(fabrica_sesion, "calendario.creado", "calendario_id", respuesta.json()["id"])
    assert fila.correlation_id == "pedido-http"


async def test_escribir_el_outbox_con_un_id_en_contexto_guarda_ese_id(fabrica_sesion):
    # Arrange
    contrato_id = uuid4()
    rechazo = CalendarioRechazado(contrato_id, uuid4(), "DURACION_INVALIDA", "Duración inválida.")

    # Act
    with establecer("id-del-contexto"):
        async with fabrica_sesion() as session, session.begin():
            await CalendarioEntregaRepositoryImpl(session).registrar_rechazo(rechazo)

    # Assert
    fila = await _outbox_con(fabrica_sesion, "calendario.rechazado", "contrato_id", str(contrato_id))
    assert fila.correlation_id == "id-del-contexto"


async def test_escribir_el_outbox_sin_contexto_guarda_un_id_nuevo_valido(fabrica_sesion):
    # Arrange
    contrato_id = uuid4()
    rechazo = CalendarioRechazado(contrato_id, uuid4(), "DURACION_INVALIDA", "Duración inválida.")

    # Act
    async with fabrica_sesion() as session, session.begin():
        await CalendarioEntregaRepositoryImpl(session).registrar_rechazo(rechazo)

    # Assert
    fila = await _outbox_con(fabrica_sesion, "calendario.rechazado", "contrato_id", str(contrato_id))
    assert es_valido(fila.correlation_id)


# ---------------------------------------------------------------------------
# Consumidor y job
# ---------------------------------------------------------------------------

async def test_un_mensaje_con_correlation_id_lo_hereda_el_evento_que_emite(fabrica_sesion):
    # Arrange
    contrato_id = uuid4()

    # Act
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), str(uuid4()),
        correlation_id="corr-saga",
    )

    # Assert
    fila = await _outbox_con(fabrica_sesion, "calendario.creado", "contrato_id", str(contrato_id))
    assert fila.correlation_id == "corr-saga"


@pytest.mark.parametrize("correlation_id", [None, "no válido"])
async def test_un_mensaje_sin_correlation_id_valido_usa_su_message_id(fabrica_sesion, correlation_id):
    # Arrange
    contrato_id, message_id = uuid4(), str(uuid4())

    # Act
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), message_id,
        correlation_id=correlation_id,
    )

    # Assert
    fila = await _outbox_con(fabrica_sesion, "calendario.creado", "contrato_id", str(contrato_id))
    assert fila.correlation_id == message_id


async def test_el_job_del_corte_abre_un_id_propio_para_su_ejecucion(fabrica_sesion):
    # Arrange — un calendario 2099 y la víspera del 2099-01-05 después de la hora de corte
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(uuid4(), uuid4()), str(uuid4())
    )
    tarea = TareaCorteEntregas(
        fabrica_sesion, _RelojFijo(datetime(2099, 1, 4, 18, 30, tzinfo=LA_PAZ)), time(18, 0)
    )

    # Act
    with establecer("id-ajeno"):
        await tarea.ejecutar_una_vez()

    # Assert
    fila = await _outbox_con(fabrica_sesion, "entregas_del_dia.confirmadas", "fecha_entrega", "2099-01-05")
    assert es_valido(fila.correlation_id)
    assert fila.correlation_id != "id-ajeno"
