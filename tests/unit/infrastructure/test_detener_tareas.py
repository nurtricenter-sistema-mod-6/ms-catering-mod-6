"""`detener()` de las tareas de fondo: absorbe la cancelación de su tarea hija, no la propia (S7497)."""

import asyncio
from datetime import time

import pytest

from catering.infrastructure.discovery.consul import RegistroConsul
from catering.infrastructure.messaging.consumidor import ConsumidorEventos
from catering.infrastructure.messaging.outbox_relay import OutboxRelay
from catering.infrastructure.tareas.corte_entregas import TareaCorteEntregas


def _relay() -> OutboxRelay:
	return OutboxRelay(None, "amqp://x", "nurtricenter.events")


def _consumidor() -> ConsumidorEventos:
	return ConsumidorEventos(None, "amqp://x", "nurtricenter.events", "cola", {})


def _corte() -> TareaCorteEntregas:
	return TareaCorteEntregas(None, None, time(18, 0))


def _consul() -> RegistroConsul:
	return RegistroConsul("http://consul", "ms-catering", 8000)


PROCESOS = pytest.mark.parametrize(
	"construir",
	[_relay, _consumidor, _corte, _consul],
	ids=["outbox", "consumidor", "corte", "consul"],
)


async def _hija_que_tarda_en_cerrar() -> None:
	try:
		await asyncio.Event().wait()
	except asyncio.CancelledError:
		# Simula un cierre lento: mientras dura, `detener()` puede ser cancelado desde afuera
		await asyncio.sleep(1)
		raise


@PROCESOS
async def test_detener_cancelado_desde_afuera_propaga_cancelled_error(construir):
	# Arrange
	proceso = construir()
	proceso._tarea = asyncio.create_task(_hija_que_tarda_en_cerrar())
	await asyncio.sleep(0)
	deteniendo = asyncio.create_task(proceso.detener())
	await asyncio.sleep(0)

	# Act
	deteniendo.cancel()

	# Assert
	with pytest.raises(asyncio.CancelledError):
		await deteniendo


@PROCESOS
async def test_detener_sin_cancelacion_externa_termina_sin_error(construir):
	# Arrange
	proceso = construir()
	proceso._tarea = asyncio.create_task(asyncio.Event().wait())
	await asyncio.sleep(0)

	# Act
	await proceso.detener()

	# Assert
	assert proceso._tarea.cancelled()
