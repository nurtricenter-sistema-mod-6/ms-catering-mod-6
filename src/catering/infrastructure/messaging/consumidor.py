"""Consumidor de eventos de integración de otros microservicios.

Una cola durable por microservicio, enlazada al exchange topic del grupo con las routing keys
que interesan. Cada mensaje se procesa en una transacción junto con su registro en
`eventos_procesados` (inbox, M5): si el broker lo reentrega, se reconoce y no se aplica dos veces.

Dead letters (M2): se declara el exchange durable `nurtricenter.events.dlx` (tipo direct, como
en el resto de servicios) y la cola durable `<cola>.dlq` enlazada a él con la routing key
`<cola>`. La cola principal se declara con `x-dead-letter-exchange` y
`x-dead-letter-routing-key`, así que todo `reject(requeue=False)` termina en la DLQ: un mensaje
nunca se descarta.

Política de reintento (M3), en `decidir`:
- contrato incumplido (`MensajeInvalidoError`: sin manejador, JSON inválido, payload que no es
  objeto, KeyError/TypeError/ValueError en el manejador): directo a la DLQ;
- regla de negocio (`CateringDomainError`): es determinista, reintentarla da lo mismo, a la DLQ;
- cualquier otro fallo se considera transitorio: en la primera entrega vuelve a la cola
  (`nack(requeue=True)`) tras una espera corta; si el mensaje ya venía `redelivered`, a la DLQ.

Despliegue: RabbitMQ no cambia los argumentos de una cola existente. Si `ms-catering.eventos`
ya existe declarada sin argumentos (versiones anteriores), la nueva declaración falla con
PRECONDITION_FAILED: en desarrollo hay que borrar esa cola una vez (desde la consola de
administración) para que el servicio la vuelva a crear con la dead letter.
"""
import asyncio
import enum
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable

import aio_pika
from aio_pika.abc import AbstractIncomingMessage, AbstractRobustConnection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from catering.domain.exceptions import CateringDomainError
from catering.infrastructure.correlacion import es_valido, establecer
from catering.infrastructure.persistence.orm_models import EventoProcesadoORM

logger = logging.getLogger(__name__)

Manejador = Callable[[AsyncSession, dict], Awaitable[None]]

EXCHANGE_DEAD_LETTER = "nurtricenter.events.dlx"


class MensajeInvalidoError(ValueError):
    """El mensaje no cumple el contrato: no tiene sentido reintentarlo."""


class Decision(enum.Enum):
    """Qué debe hacer el broker con una entrega ya procesada."""

    CONFIRMAR = "confirmar"
    REINTENTAR = "reintentar"
    AL_DEAD_LETTER = "al_dead_letter"


def decidir(error: BaseException | None, redelivered: bool) -> Decision:
    """Política M3: un solo reintento para lo transitorio; lo determinista va directo a la DLQ."""
    if error is None:
        return Decision.CONFIRMAR
    if isinstance(error, MensajeInvalidoError | CateringDomainError):
        return Decision.AL_DEAD_LETTER
    return Decision.AL_DEAD_LETTER if redelivered else Decision.REINTENTAR


class ConsumidorEventos:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        rabbitmq_url: str,
        exchange: str,
        cola: str,
        manejadores: dict[str, Manejador],
        exchange_dead_letter: str = EXCHANGE_DEAD_LETTER,
    ) -> None:
        self._session_factory = session_factory
        self._rabbitmq_url = rabbitmq_url
        self._exchange_nombre = exchange
        self._cola_nombre = cola
        self._manejadores = manejadores
        self._exchange_dead_letter = exchange_dead_letter
        self._conexion: AbstractRobustConnection | None = None
        self._tarea: asyncio.Task | None = None

    def iniciar(self) -> None:
        self._tarea = asyncio.create_task(self._conectar(), name="consumidor-eventos")

    async def detener(self) -> None:
        if self._tarea is not None:
            self._tarea.cancel()
            try:
                await self._tarea
            except asyncio.CancelledError:
                pass
        if self._conexion is not None:
            await self._conexion.close()

    async def _conectar(self) -> None:
        # El broker puede arrancar después que el servicio: se reintenta hasta conectar.
        # connect_robust reconecta solo y restaura cola y consumidor si la conexión se cae.
        while True:
            try:
                self._conexion = await aio_pika.connect_robust(self._rabbitmq_url, timeout=5)
                break
            except Exception as error:
                logger.warning("RabbitMQ no disponible (%s); reintento en 5 s", error)
                await asyncio.sleep(5)
        canal = await self._conexion.channel()
        await canal.set_qos(prefetch_count=10)
        cola = await self._declarar_topologia(canal)
        await cola.consume(self._al_recibir)
        logger.info("Consumiendo %s ← %s", self._cola_nombre, ", ".join(self._manejadores))

    async def _declarar_topologia(self, canal):
        """M2: DLX + `<cola>.dlq`, y la cola principal desviando sus rechazos a la DLX."""
        exchange = await canal.declare_exchange(
            self._exchange_nombre, aio_pika.ExchangeType.TOPIC, durable=True
        )
        dead_letter = await canal.declare_exchange(
            self._exchange_dead_letter, aio_pika.ExchangeType.DIRECT, durable=True
        )
        cola_dlq = await canal.declare_queue(f"{self._cola_nombre}.dlq", durable=True)
        await cola_dlq.bind(dead_letter, routing_key=self._cola_nombre)
        cola = await canal.declare_queue(
            self._cola_nombre,
            durable=True,
            arguments={
                "x-dead-letter-exchange": self._exchange_dead_letter,
                "x-dead-letter-routing-key": self._cola_nombre,
            },
        )
        for routing_key in self._manejadores:
            await cola.bind(exchange, routing_key=routing_key)
        return cola

    async def _al_recibir(self, mensaje: AbstractIncomingMessage) -> None:
        error: Exception | None = None
        try:
            await self.procesar(
                mensaje.routing_key or "", mensaje.body, mensaje.message_id, mensaje.correlation_id
            )
        except Exception as fallo:  # noqa: BLE001 — la clasificación la hace `decidir`
            error = fallo
        decision = decidir(error, bool(mensaje.redelivered))

        if decision is Decision.CONFIRMAR:
            await mensaje.ack()
        elif decision is Decision.REINTENTAR:
            logger.warning(
                "Fallo transitorio al procesar %s (%r); se reintentará una vez",
                mensaje.routing_key,
                error,
            )
            await asyncio.sleep(1)
            await mensaje.nack(requeue=True)
        else:
            logger.error(
                "Mensaje %s (%s) enviado a la DLQ (redelivered=%s): %r",
                mensaje.message_id,
                mensaje.routing_key,
                mensaje.redelivered,
                error,
                exc_info=error,
            )
            await mensaje.reject(requeue=False)

    async def procesar(
        self,
        routing_key: str,
        cuerpo: bytes,
        message_id: str | None,
        correlation_id: str | None = None,
    ) -> bool:
        """Aplica el evento una sola vez. Devuelve False si ya se había procesado.

        H3: el `correlation_id` del mensaje (o, si falta o no es válido, el id efectivo del
        mensaje) es el contexto mientras corre el manejador: los eventos que emite lo heredan.
        """
        # Sin message_id (otro productor no lo envía) se usa el hash del contenido.
        id_efectivo = message_id or hashlib.sha256(routing_key.encode() + cuerpo).hexdigest()
        # [:64]: la columna `outbox.correlation_id` es de 64 (el inbox admite 100).
        contexto = correlation_id if es_valido(correlation_id) else id_efectivo[:64]
        with establecer(contexto):
            return await self._procesar(routing_key, cuerpo, id_efectivo)

    async def _procesar(self, routing_key: str, cuerpo: bytes, id_mensaje: str) -> bool:
        manejador = self._manejadores.get(routing_key)
        if manejador is None:
            raise MensajeInvalidoError(f"Sin manejador para {routing_key}")
        try:
            payload = json.loads(cuerpo)
        except ValueError as error:
            raise MensajeInvalidoError(f"JSON inválido: {error}") from error
        if not isinstance(payload, dict):
            raise MensajeInvalidoError("El payload debe ser un objeto JSON")
        try:
            async with self._session_factory() as session, session.begin():
                if await session.get(EventoProcesadoORM, id_mensaje) is not None:
                    logger.info("Evento %s ya procesado; se ignora", id_mensaje)
                    return False
                try:
                    await manejador(session, payload)
                except (KeyError, TypeError, ValueError) as error:
                    raise MensajeInvalidoError(f"Contrato incumplido: {error!r}") from error
                session.add(EventoProcesadoORM(message_id=id_mensaje, routing_key=routing_key))
        except IntegrityError as error:
            # Solo el choque con el inbox es "ya procesado". Cualquier otra
            # restricción (p. ej. un calendario activo por paciente) se propaga: fallo
            # transitorio, un reintento —que ya ve el estado ganador— y después la DLQ (M3).
            if not _es_choque_del_inbox(error):
                raise
            logger.info("Evento %s procesado en paralelo por otra réplica", id_mensaje)
            return False
        logger.info("Procesado %s (%s)", routing_key, id_mensaje)
        return True


_RESTRICCION_INBOX = f"{EventoProcesadoORM.__tablename__}_pkey"


def _es_choque_del_inbox(error: IntegrityError) -> bool:
    """La violación es de la clave primaria del inbox (otra réplica registró el mismo mensaje)."""
    causa = getattr(error.orig, "__cause__", None)
    restriccion = getattr(causa, "constraint_name", None)
    if restriccion is not None:
        return restriccion == _RESTRICCION_INBOX
    return _RESTRICCION_INBOX in str(error.orig)


def campo(payload: dict, *nombres: str):
    """Lee el primer nombre presente: los productores .NET publican camelCase y los Python snake_case."""
    for nombre in nombres:
        if nombre in payload:
            return payload[nombre]
    raise KeyError(nombres[0])
