"""Lógica pura del consumidor: validación del mensaje, lectura de campos camelCase/snake_case,
política de reintento (M3) y topología de dead letters (M2).

Las ramas que abren transacción (inbox, manejadores) se ejercitan contra PostgreSQL real en
`tests/integration/test_consumidor_inbox_dlq.py`.
"""
import aio_pika
import pytest

from catering.infrastructure.messaging import consumidor as modulo_consumidor

from catering.domain.exceptions import CalendarioNoEncontradoError, CateringDomainError
from catering.infrastructure.messaging.consumidor import (
    ConsumidorEventos,
    Decision,
    MensajeInvalidoError,
    campo,
    decidir,
)


def _consumidor() -> ConsumidorEventos:
    async def _manejador(session, payload):
        raise AssertionError("no debería llegar al manejador")

    return ConsumidorEventos(
        None, "amqp://x", "nurtricenter.events", "cola", {"contrato.cancelado": _manejador}
    )


def test_campo_lee_el_nombre_camel_case_de_productores_dotnet():
    # Act / Assert
    assert campo({"contratoId": "c1"}, "contratoId", "contrato_id") == "c1"


def test_campo_lee_el_nombre_snake_case_si_no_hay_camel_case():
    # Act / Assert
    assert campo({"contrato_id": "c1"}, "contratoId", "contrato_id") == "c1"


def test_campo_ausente_lanza_key_error():
    # Act / Assert
    with pytest.raises(KeyError):
        campo({}, "contratoId", "contrato_id")


async def test_procesar_routing_key_sin_manejador_es_mensaje_invalido():
    # Act / Assert
    with pytest.raises(MensajeInvalidoError):
        await _consumidor().procesar("otra.cosa", b"{}", "m1")


async def test_procesar_json_invalido_es_mensaje_invalido():
    # Act / Assert
    with pytest.raises(MensajeInvalidoError):
        await _consumidor().procesar("contrato.cancelado", b"no-es-json", "m1")


async def test_procesar_payload_que_no_es_objeto_es_mensaje_invalido():
    # Act / Assert
    with pytest.raises(MensajeInvalidoError):
        await _consumidor().procesar("contrato.cancelado", b"[1, 2]", "m1")


class _MensajeFalso:
    """Lo mínimo de AbstractIncomingMessage que usa el consumidor: registra cómo se confirmó."""

    routing_key = "contrato.cancelado"
    body = b"{}"
    message_id = "m1"
    correlation_id = "corr-1"

    def __init__(self, redelivered: bool = False) -> None:
        self.redelivered = redelivered
        self.resultado: str | None = None

    async def ack(self) -> None:
        self.resultado = "ack"

    async def reject(self, requeue: bool) -> None:
        self.resultado = f"reject(requeue={requeue})"

    async def nack(self, requeue: bool) -> None:
        self.resultado = f"nack(requeue={requeue})"


async def _recibir(monkeypatch, efecto, redelivered: bool = False) -> str:
    consumidor = _consumidor()

    async def _procesar(routing_key, cuerpo, message_id, correlation_id=None):
        if efecto is not None:
            raise efecto
        return True

    async def _sin_espera(segundos):
        return None

    monkeypatch.setattr(consumidor, "procesar", _procesar)
    monkeypatch.setattr(modulo_consumidor.asyncio, "sleep", _sin_espera)
    mensaje = _MensajeFalso(redelivered)
    await consumidor._al_recibir(mensaje)
    return mensaje.resultado


async def test_mensaje_procesado_se_confirma_con_ack(monkeypatch):
    # Act / Assert
    assert await _recibir(monkeypatch, None) == "ack"


async def test_mensaje_invalido_se_rechaza_sin_reencolar(monkeypatch):
    # Act / Assert — reintentarlo no lo arreglaría
    assert await _recibir(monkeypatch, MensajeInvalidoError("x")) == "reject(requeue=False)"


async def test_fallo_transitorio_se_devuelve_a_la_cola_para_reintentar(monkeypatch):
    # Act / Assert — p. ej. la BD estaba caída
    assert await _recibir(monkeypatch, RuntimeError("BD caída")) == "nack(requeue=True)"


async def test_fallo_transitorio_reentregado_va_a_la_dlq_sin_reencolar(monkeypatch):
    # Act / Assert — M3: un solo reintento; si vuelve a fallar, a la DLQ y no en bucle
    resultado = await _recibir(monkeypatch, RuntimeError("BD caída"), redelivered=True)

    assert resultado == "reject(requeue=False)"


async def test_mensaje_invalido_reentregado_va_a_la_dlq_sin_reencolar(monkeypatch):
    # Act / Assert
    resultado = await _recibir(monkeypatch, MensajeInvalidoError("x"), redelivered=True)

    assert resultado == "reject(requeue=False)"


async def test_regla_de_negocio_incumplida_va_directo_a_la_dlq(monkeypatch):
    # Act / Assert — es determinista: reintentarla daría el mismo error
    resultado = await _recibir(monkeypatch, CalendarioNoEncontradoError("c1"))

    assert resultado == "reject(requeue=False)"


# ---------------------------------------------------------------------------
# decidir: la política M3 como función pura
# ---------------------------------------------------------------------------

def test_decidir_sin_error_confirma_el_mensaje():
    # Act / Assert
    assert decidir(None, redelivered=False) is Decision.CONFIRMAR


def test_decidir_contrato_incumplido_primera_entrega_va_a_dead_letter():
    # Act / Assert
    assert decidir(MensajeInvalidoError("x"), redelivered=False) is Decision.AL_DEAD_LETTER


def test_decidir_regla_de_negocio_primera_entrega_va_a_dead_letter():
    # Act / Assert
    assert decidir(CateringDomainError("x"), redelivered=False) is Decision.AL_DEAD_LETTER


def test_decidir_fallo_transitorio_primera_entrega_se_reintenta():
    # Act / Assert
    assert decidir(ConnectionError("x"), redelivered=False) is Decision.REINTENTAR


def test_decidir_fallo_transitorio_reentregado_va_a_dead_letter():
    # Act / Assert
    assert decidir(ConnectionError("x"), redelivered=True) is Decision.AL_DEAD_LETTER


# ---------------------------------------------------------------------------
# Topología M2: DLX + cola .dlq + argumentos de dead letter en la cola principal
# ---------------------------------------------------------------------------

class _ColaFalsa:
    def __init__(self, nombre: str) -> None:
        self.nombre = nombre
        self.enlaces: list[tuple[str, str]] = []

    async def bind(self, exchange, routing_key: str) -> None:
        self.enlaces.append((exchange.nombre, routing_key))


class _ExchangeFalso:
    def __init__(self, nombre: str, tipo) -> None:
        self.nombre = nombre
        self.tipo = tipo


class _CanalFalso:
    """Registra lo que el consumidor declara en el broker."""

    def __init__(self) -> None:
        self.exchanges: dict[str, tuple] = {}
        self.colas: dict[str, tuple] = {}
        self.objetos_cola: dict[str, _ColaFalsa] = {}

    async def declare_exchange(self, nombre, tipo, durable=False):
        self.exchanges[nombre] = (tipo, durable)
        return _ExchangeFalso(nombre, tipo)

    async def declare_queue(self, nombre, durable=False, arguments=None):
        self.colas[nombre] = (durable, arguments)
        self.objetos_cola[nombre] = _ColaFalsa(nombre)
        return self.objetos_cola[nombre]


async def _declarar() -> _CanalFalso:
    canal = _CanalFalso()
    await _consumidor()._declarar_topologia(canal)
    return canal


async def test_declarar_topologia_crea_la_dlx_durable_de_tipo_direct():
    # Act
    canal = await _declarar()

    # Assert
    assert canal.exchanges["nurtricenter.events.dlx"] == (aio_pika.ExchangeType.DIRECT, True)


async def test_declarar_topologia_crea_la_cola_dlq_durable_enlazada_a_la_dlx():
    # Act
    canal = await _declarar()

    # Assert
    assert canal.colas["cola.dlq"] == (True, None)
    assert canal.objetos_cola["cola.dlq"].enlaces == [("nurtricenter.events.dlx", "cola")]


async def test_declarar_topologia_la_cola_principal_desvia_los_rechazos_a_la_dlx():
    # Act
    canal = await _declarar()

    # Assert
    durable, argumentos = canal.colas["cola"]
    assert durable is True
    assert argumentos == {
        "x-dead-letter-exchange": "nurtricenter.events.dlx",
        "x-dead-letter-routing-key": "cola",
    }


async def test_declarar_topologia_enlaza_la_cola_principal_a_cada_routing_key():
    # Act
    canal = await _declarar()

    # Assert
    assert canal.exchanges["nurtricenter.events"] == (aio_pika.ExchangeType.TOPIC, True)
    assert canal.objetos_cola["cola"].enlaces == [("nurtricenter.events", "contrato.cancelado")]


async def test_declarar_topologia_usa_la_dlx_configurada_en_el_constructor():
    # Arrange
    canal = _CanalFalso()
    consumidor = ConsumidorEventos(
        None, "amqp://x", "nurtricenter.events", "cola", {}, exchange_dead_letter="otra.dlx"
    )

    # Act
    await consumidor._declarar_topologia(canal)

    # Assert
    assert "otra.dlx" in canal.exchanges
    assert canal.colas["cola"][1]["x-dead-letter-exchange"] == "otra.dlx"


async def test_al_recibir_pasa_el_correlation_id_del_mensaje_a_procesar(monkeypatch):
    # Arrange
    consumidor = _consumidor()
    recibido: list[str | None] = []

    async def _procesar(routing_key, cuerpo, message_id, correlation_id=None):
        recibido.append(correlation_id)
        return True

    monkeypatch.setattr(consumidor, "procesar", _procesar)

    # Act
    await consumidor._al_recibir(_MensajeFalso())

    # Assert
    assert recibido == ["corr-1"]
