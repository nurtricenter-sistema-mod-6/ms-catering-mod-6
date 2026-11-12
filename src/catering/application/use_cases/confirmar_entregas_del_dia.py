import logging
from datetime import time, timedelta

from catering.application.reloj import ZONA_NEGOCIO, Reloj
from catering.domain.model.corte import EntregasDelDiaConfirmadas
from catering.domain.repositories import CalendarioEntregaRepository

logger = logging.getLogger(__name__)


class ConfirmarEntregasDelDiaUseCase:
    """Corte D-1 (S11): en la víspera, desde la hora de corte de La Paz, confirma las entregas de mañana.

    Un corte por fecha: si ya se registró, no hace nada (idempotencia por `fecha_entrega`). Con
    varias réplicas, la clave primaria de `cortes_entregas` hace que solo una lo confirme.

    Recuperación (decisión 6A, L28): antes de la hora de corte, si el corte de HOY no se registró
    (el servicio estuvo caído desde la hora de corte de ayer hasta la medianoche), se confirma
    tarde. Solo hoy: los días anteriores ya pasaron.
    """

    def __init__(self, repo: CalendarioEntregaRepository, reloj: Reloj, hora_corte: time) -> None:
        self._repo = repo
        self._reloj = reloj
        self._hora_corte = hora_corte

    async def ejecutar(self) -> bool:
        # Una sola lectura del reloj: cerca de la medianoche, una segunda podría ser otro día.
        ahora = self._reloj.ahora().astimezone(ZONA_NEGOCIO)
        if ahora.time() < self._hora_corte:
            fecha_entrega = ahora.date()
        else:
            fecha_entrega = ahora.date() + timedelta(days=1)
        if await self._repo.corte_registrado(fecha_entrega):
            return False
        if fecha_entrega == ahora.date():
            logger.warning("Corte D-1 de %s perdido; se recupera a las %s", fecha_entrega, ahora.time())
        calendarios = await self._repo.listar_con_entregas_en_fecha(fecha_entrega)
        corte = EntregasDelDiaConfirmadas.armar(fecha_entrega, calendarios, ahora)
        await self._repo.registrar_corte(corte)
        return True
