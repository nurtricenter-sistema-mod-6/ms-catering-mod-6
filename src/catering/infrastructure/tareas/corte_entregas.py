"""Job diario del corte D-1: publica `entregas_del_dia.confirmadas` en la víspera.

Cada `intervalo` segundos revisa si ya pasó la hora de corte de La Paz (D7) y, si el corte de
mañana todavía no existe, lo registra junto con su fila de outbox en una sola transacción. El
relay del outbox lo publica después. Con varias réplicas, la clave primaria de `cortes_entregas`
deja pasar una sola: la otra choca con `IntegrityError`, se revierte y no publica nada.
"""
import asyncio
import logging
from datetime import time

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from catering.application.reloj import Reloj
from catering.application.use_cases.confirmar_entregas_del_dia import ConfirmarEntregasDelDiaUseCase
from catering.infrastructure.correlacion import establecer, nuevo
from catering.infrastructure.persistence.calendario_repository_impl import (
    CalendarioEntregaRepositoryImpl,
)

logger = logging.getLogger(__name__)


class TareaCorteEntregas:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        reloj: Reloj,
        hora_corte: time,
        intervalo_segundos: float = 60.0,
    ) -> None:
        self._session_factory = session_factory
        self._reloj = reloj
        self._hora_corte = hora_corte
        self._intervalo = intervalo_segundos
        self._tarea: asyncio.Task | None = None

    def iniciar(self) -> None:
        self._tarea = asyncio.create_task(self._bucle(), name="corte-entregas-d-1")

    async def detener(self) -> None:
        if self._tarea is not None:
            self._tarea.cancel()
            try:
                await self._tarea
            except asyncio.CancelledError:
                pass

    async def _bucle(self) -> None:
        logger.info("Corte D-1 iniciado (hora de corte %s, America/La_Paz)", self._hora_corte)
        while True:
            try:
                await self.ejecutar_una_vez()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error inesperado en el corte D-1; se reintenta en la próxima vuelta")
            await asyncio.sleep(self._intervalo)

    async def ejecutar_una_vez(self) -> bool:
        """Confirma el corte de mañana si corresponde. Devuelve True si lo registró esta vuelta."""
        # H3: cada ejecución del job es una operación propia con su id de correlación.
        with establecer(nuevo()):
            return await self._ejecutar()

    async def _ejecutar(self) -> bool:
        try:
            async with self._session_factory() as session, session.begin():
                caso_de_uso = ConfirmarEntregasDelDiaUseCase(
                    CalendarioEntregaRepositoryImpl(session), self._reloj, self._hora_corte
                )
                confirmado = await caso_de_uso.ejecutar()
        except IntegrityError:
            logger.info("Otra réplica ya registró el corte de mañana")
            return False
        if confirmado:
            logger.info("Corte D-1 confirmado (%s)", self._reloj.hoy_negocio())
        return confirmado
