"""Relay del Transactional Outbox (M4, K4) contra PostgreSQL real.

El único doble es el broker (`_ExchangeFalso`): la suite no tiene un RabbitMQ propio y el del
sistema tiene consumidores reales. Base, ORM, transacción y bloqueo son los de producción.

Tope de intentos: una fila que falla siempre con el broker disponible se aparta (`fallido_en`)
al llegar a `TOPE_INTENTOS` y deja de bloquear a las que vienen detrás. Una caída del broker no
cuenta intentos.

El relay recibe la fixture `fabrica_sesion` como `session_factory`: su `session.begin()` es un
SAVEPOINT dentro de la transacción externa del test, así que todo se revierte al terminar. La
base no se asume vacía: dentro de esa transacción se marcan como publicadas las pendientes que
ya hubiera, y se siembran dos filas propias.

La concurrencia entre réplicas (`FOR UPDATE SKIP LOCKED`) necesita dos conexiones y no se puede
probar dentro de una sola transacción reversible: la prueban los relays .NET, que usan el mismo
patrón. El relay es el mismo que el de ms-plan-nutricional.
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from catering.infrastructure.messaging.outbox_relay import TOPE_INTENTOS, OutboxRelay
from catering.infrastructure.persistence.orm_models import OutboxORM

pytestmark = pytest.mark.integration

_BASE = datetime(2026, 3, 10, 16, 0, tzinfo=timezone.utc)


class _ExchangeFalso:
    """Publica en memoria; los ids de `falla_siempre` se rechazan como un nack del broker."""

    def __init__(self, falla_siempre: set[UUID] | None = None) -> None:
        self.falla_siempre = falla_siempre or set()
        self.publicados: list[UUID] = []
        self.correlation_ids: dict[UUID, str | None] = {}

    async def publish(self, mensaje, routing_key: str) -> None:
        id_fila = UUID(mensaje.message_id)
        if id_fila in self.falla_siempre:
            raise RuntimeError("nack simulado")
        self.publicados.append(id_fila)
        self.correlation_ids[id_fila] = mensaje.correlation_id


class _RelaySinBroker(OutboxRelay):
    """El relay real con el exchange falso en lugar de RabbitMQ: la base es la real."""

    def __init__(self, fabrica_sesion, exchange: _ExchangeFalso | None, broker_caido: bool = False) -> None:
        super().__init__(fabrica_sesion, "amqp://no-se-usa/", "nurtricenter.events")
        self._exchange_falso = exchange
        self._broker_caido = broker_caido

    async def _obtener_exchange(self):
        if self._broker_caido:
            raise ConnectionError("broker caído simulado")
        return self._exchange_falso


async def _sembrar_dos_filas(fabrica_sesion) -> tuple[UUID, UUID]:
    primera, siguiente = uuid4(), uuid4()
    async with fabrica_sesion() as session, session.begin():
        await session.execute(
            update(OutboxORM)
            .where(OutboxORM.publicado_en.is_(None), OutboxORM.fallido_en.is_(None))
            .values(publicado_en=_BASE)
        )
        session.add_all([
            OutboxORM(id=primera, tipo="PruebaRelay", routing_key="prueba.relay", payload={},
                      ocurrido_en=_BASE.replace(minute=1)),
            OutboxORM(id=siguiente, tipo="PruebaRelay", routing_key="prueba.relay", payload={},
                      ocurrido_en=_BASE.replace(minute=2)),
        ])
    return primera, siguiente


async def _leer(fabrica_sesion, id_fila: UUID) -> OutboxORM:
    async with fabrica_sesion() as session:
        return (await session.execute(select(OutboxORM).where(OutboxORM.id == id_fila))).scalar_one()


async def test_fila_que_falla_siempre_tras_el_tope_se_marca_fallida_y_la_siguiente_se_publica(fabrica_sesion):
    # Arrange
    envenenada, siguiente = await _sembrar_dos_filas(fabrica_sesion)
    exchange = _ExchangeFalso(falla_siempre={envenenada})
    relay = _RelaySinBroker(fabrica_sesion, exchange)

    # Act
    for _ in range(TOPE_INTENTOS):
        await relay.publicar_pendientes()

    # Assert
    fila = await _leer(fabrica_sesion, envenenada)
    assert fila.intentos == TOPE_INTENTOS
    assert fila.fallido_en is not None
    assert fila.publicado_en is None
    assert (await _leer(fabrica_sesion, siguiente)).publicado_en is not None
    assert exchange.publicados == [siguiente]


async def test_broker_caido_no_incrementa_intentos(fabrica_sesion):
    # Arrange
    primera, _ = await _sembrar_dos_filas(fabrica_sesion)
    relay = _RelaySinBroker(fabrica_sesion, exchange=None, broker_caido=True)

    # Act
    publicados = await relay.publicar_pendientes()

    # Assert
    fila = await _leer(fabrica_sesion, primera)
    assert publicados == 0
    assert fila.intentos == 0
    assert fila.ultimo_error is None
    assert fila.publicado_en is None


async def test_falla_una_vez_incrementa_intentos_y_guarda_el_error_sin_publicar_las_siguientes(fabrica_sesion):
    # Arrange
    primera, siguiente = await _sembrar_dos_filas(fabrica_sesion)
    exchange = _ExchangeFalso(falla_siempre={primera})
    relay = _RelaySinBroker(fabrica_sesion, exchange)

    # Act
    await relay.publicar_pendientes()

    # Assert
    fila = await _leer(fabrica_sesion, primera)
    assert fila.intentos == 1
    assert "nack simulado" in fila.ultimo_error
    assert fila.fallido_en is None
    assert (await _leer(fabrica_sesion, siguiente)).publicado_en is None
    assert exchange.publicados == []


async def test_el_relay_publica_el_correlation_id_de_la_fila_o_su_id_si_no_tiene(fabrica_sesion):
    # Arrange — la segunda fila imita una escrita antes de H3 (sin correlation_id)
    con_id, sin_id = await _sembrar_dos_filas(fabrica_sesion)
    async with fabrica_sesion() as session, session.begin():
        await session.execute(update(OutboxORM).where(OutboxORM.id == con_id).values(correlation_id="pedido-relay"))
        await session.execute(update(OutboxORM).where(OutboxORM.id == sin_id).values(correlation_id=None))
    exchange = _ExchangeFalso()
    relay = _RelaySinBroker(fabrica_sesion, exchange)

    # Act
    await relay.publicar_pendientes()

    # Assert
    assert exchange.correlation_ids == {con_id: "pedido-relay", sin_id: str(sin_id)}
