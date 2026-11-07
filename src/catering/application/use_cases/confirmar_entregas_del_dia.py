from datetime import time, timedelta

from catering.application.reloj import ZONA_NEGOCIO, Reloj
from catering.domain.model.corte import EntregasDelDiaConfirmadas
from catering.domain.repositories import CalendarioEntregaRepository


class ConfirmarEntregasDelDiaUseCase:
    """Corte D-1 (S11): en la víspera, desde la hora de corte de La Paz, confirma las entregas de mañana.

    Un corte por fecha: si ya se registró, no hace nada (idempotencia por `fecha_entrega`). Con
    varias réplicas, la clave primaria de `cortes_entregas` hace que solo una lo confirme.
    """

    def __init__(self, repo: CalendarioEntregaRepository, reloj: Reloj, hora_corte: time) -> None:
        self._repo = repo
        self._reloj = reloj
        self._hora_corte = hora_corte

    async def ejecutar(self) -> bool:
        ahora = self._reloj.ahora().astimezone(ZONA_NEGOCIO)
        if ahora.time() < self._hora_corte:
            return False
        # Una sola lectura del reloj: cerca de la medianoche, una segunda podría ser otro día.
        fecha_entrega = ahora.date() + timedelta(days=1)
        if await self._repo.corte_registrado(fecha_entrega):
            return False
        calendarios = await self._repo.listar_con_entregas_en_fecha(fecha_entrega)
        corte = EntregasDelDiaConfirmadas.armar(fecha_entrega, calendarios, ahora)
        await self._repo.registrar_corte(corte)
        return True
