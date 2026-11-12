"""Pruebas de integración del inbox del consumidor de eventos (M3, M5).

Se ejercita `ConsumidorEventos.procesar` contra PostgreSQL real, sin broker ni dobles: el
manejador es una función de verdad que escribe en la misma sesión que el inbox. Lo que se
verifica es la atomicidad de M5: si el manejador falla —sea un fallo transitorio que irá a
reintento o a la DLQ, o un contrato incumplido que irá directo a la DLQ— la transacción se
revierte entera y **no queda fila de inbox**, de modo que la reentrega o el reprocesamiento
desde la DLQ vuelven a aplicar el evento.

Aislamiento: `procesar` abre sus propias sesiones desde una fábrica. La fábrica de estos tests
se ata a una conexión con una transacción externa y `join_transaction_mode="create_savepoint"`,
igual que la fixture `cliente` del conftest; al terminar se revierte la transacción externa y
la base queda como estaba. Los `message_id` son únicos (uuid4): no se asume una base vacía.
"""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from catering.infrastructure.messaging.consumidor import ConsumidorEventos, MensajeInvalidoError
from catering.infrastructure.persistence.orm_models import CorteEntregasORM, EventoProcesadoORM

pytestmark = pytest.mark.integration

ROUTING_KEY = "contrato.cancelado"


@pytest_asyncio.fixture
async def fabrica_sesion(motor_test):
    """Sesiones atadas a una transacción externa que se revierte al terminar el test."""
    conexion = await motor_test.connect()
    transaccion = await conexion.begin()
    try:
        yield async_sessionmaker(
            bind=conexion,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
    finally:
        await transaccion.rollback()
        await conexion.close()


async def _efecto_y_fallo_transitorio(session, payload):
    # El efecto se escribe en la sesión del inbox y después el manejador falla.
    session.add(EventoProcesadoORM(message_id=payload["efecto"], routing_key="efecto.de.prueba"))
    await session.flush()
    raise ConnectionError("broker de otro servicio caído")


async def _efecto_y_contrato_incumplido(session, payload):
    session.add(EventoProcesadoORM(message_id=payload["efecto"], routing_key="efecto.de.prueba"))
    await session.flush()
    return payload["campo_que_no_existe"]


async def _efecto_correcto(session, payload):
    session.add(EventoProcesadoORM(message_id=payload["efecto"], routing_key="efecto.de.prueba"))


def _consumidor(fabrica, manejador) -> ConsumidorEventos:
    return ConsumidorEventos(
        fabrica, "amqp://sin-broker", "nurtricenter.events", "ms-catering.eventos",
        {ROUTING_KEY: manejador},
    )


async def _fila(fabrica, message_id: str):
    async with fabrica() as session:
        return await session.get(EventoProcesadoORM, message_id)


async def test_procesar_con_fallo_transitorio_del_manejador_no_deja_inbox_ni_efecto(fabrica_sesion):
    # Arrange
    message_id, efecto = f"it-{uuid4()}", f"it-efecto-{uuid4()}"
    cuerpo = f'{{"efecto": "{efecto}"}}'.encode()
    consumidor = _consumidor(fabrica_sesion, _efecto_y_fallo_transitorio)

    # Act
    with pytest.raises(ConnectionError):
        await consumidor.procesar(ROUTING_KEY, cuerpo, message_id)

    # Assert — se revirtió todo: la reentrega podrá aplicarlo
    assert await _fila(fabrica_sesion, message_id) is None
    assert await _fila(fabrica_sesion, efecto) is None


async def test_procesar_con_contrato_incumplido_no_deja_inbox_ni_efecto(fabrica_sesion):
    # Arrange
    message_id, efecto = f"it-{uuid4()}", f"it-efecto-{uuid4()}"
    cuerpo = f'{{"efecto": "{efecto}"}}'.encode()
    consumidor = _consumidor(fabrica_sesion, _efecto_y_contrato_incumplido)

    # Act
    with pytest.raises(MensajeInvalidoError):
        await consumidor.procesar(ROUTING_KEY, cuerpo, message_id)

    # Assert
    assert await _fila(fabrica_sesion, message_id) is None
    assert await _fila(fabrica_sesion, efecto) is None


async def test_procesar_con_manejador_correcto_guarda_inbox_y_efecto_juntos(fabrica_sesion):
    # Arrange
    message_id, efecto = f"it-{uuid4()}", f"it-efecto-{uuid4()}"
    cuerpo = f'{{"efecto": "{efecto}"}}'.encode()
    consumidor = _consumidor(fabrica_sesion, _efecto_correcto)

    # Act
    aplicado = await consumidor.procesar(ROUTING_KEY, cuerpo, message_id)

    # Assert
    assert aplicado is True
    assert (await _fila(fabrica_sesion, message_id)).routing_key == ROUTING_KEY
    assert await _fila(fabrica_sesion, efecto) is not None


async def test_procesar_mensaje_ya_registrado_en_inbox_devuelve_false_sin_reaplicar(fabrica_sesion):
    # Arrange
    message_id = f"it-{uuid4()}"
    consumidor = _consumidor(fabrica_sesion, _efecto_correcto)
    await consumidor.procesar(ROUTING_KEY, f'{{"efecto": "it-efecto-{uuid4()}"}}'.encode(), message_id)
    segundo_efecto = f"it-efecto-{uuid4()}"

    # Act
    aplicado = await consumidor.procesar(
        ROUTING_KEY, f'{{"efecto": "{segundo_efecto}"}}'.encode(), message_id
    )

    # Assert
    assert aplicado is False
    assert await _fila(fabrica_sesion, segundo_efecto) is None


async def _inbox_ganado_por_otra_replica(session, payload):
    # Otra réplica registró el mismo message_id antes del commit: el INSERT del inbox choca.
    await session.execute(
        insert(EventoProcesadoORM).values(message_id=payload["message_id"], routing_key=ROUTING_KEY)
    )


async def _otra_violacion_de_integridad(session, payload):
    # Una restricción que no es la del inbox (decisión 5A, L28): no es un duplicado del mensaje.
    for _ in range(2):
        await session.execute(
            insert(CorteEntregasORM).values(
                fecha_entrega=date(2020, 1, 1), total_entregas=0, confirmado_en=datetime(2020, 1, 1, 12, 0, tzinfo=timezone.utc)
            )
        )


async def test_procesar_con_el_inbox_ganado_por_otra_replica_devuelve_false(fabrica_sesion):
    # Arrange
    message_id = f"it-{uuid4()}"
    consumidor = _consumidor(fabrica_sesion, _inbox_ganado_por_otra_replica)

    # Act
    aplicado = await consumidor.procesar(
        ROUTING_KEY, f'{{"message_id": "{message_id}"}}'.encode(), message_id
    )

    # Assert
    assert aplicado is False


async def test_procesar_con_otra_violacion_de_integridad_la_propaga_sin_dejar_inbox(fabrica_sesion):
    # Arrange
    message_id = f"it-{uuid4()}"
    consumidor = _consumidor(fabrica_sesion, _otra_violacion_de_integridad)

    # Act / Assert
    with pytest.raises(IntegrityError):
        await consumidor.procesar(ROUTING_KEY, b"{}", message_id)
    assert await _fila(fabrica_sesion, message_id) is None
