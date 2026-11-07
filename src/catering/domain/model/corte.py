"""Corte D-1 (S11): las entregas de mañana quedan confirmadas para que producción las prepare.

El corte se arma en la víspera, después de la hora de corte en America/La_Paz. A esa hora la
regla de 2 días de anticipación ya no permite cambiar las entregas de mañana, así que lo que se
confirma es definitivo: la dirección vigente de cada día y sin los días sin entrega.
"""
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from catering.domain.model.calendario_entrega import CalendarioEntrega
from catering.domain.model.enums import EstadoCalendario, EstadoEntrega
from catering.domain.model.value_objects import DireccionEntrega


@dataclass(frozen=True)
class EntregaConfirmada:
    entrega_id: UUID
    calendario_id: UUID
    contrato_id: UUID | None
    paciente_id: UUID
    plan_nutricional_id: UUID | None
    numero_dia: int
    direccion_entrega: DireccionEntrega


@dataclass(frozen=True)
class EntregasDelDiaConfirmadas:
    fecha_entrega: date
    entregas: tuple[EntregaConfirmada, ...]
    confirmado_en: datetime

    @classmethod
    def armar(
        cls, fecha_entrega: date, calendarios: list[CalendarioEntrega], confirmado_en: datetime
    ) -> "EntregasDelDiaConfirmadas":
        """Toma las entregas PROGRAMADA de esa fecha de los calendarios ACTIVO.

        Quedan fuera los días sin entrega (SIN_ENTREGA), las canceladas y los calendarios que no
        están activos (cancelados, completados o descartados por la saga).
        """
        entregas = [
            EntregaConfirmada(
                entrega_id=entrega.id,
                calendario_id=calendario.id,
                contrato_id=calendario.contrato_id,
                paciente_id=calendario.paciente_id,
                plan_nutricional_id=entrega.plan_nutricional_id,
                numero_dia=(entrega.fecha - calendario.fecha_inicio).days + 1,
                direccion_entrega=entrega.direccion,
            )
            for calendario in calendarios
            if calendario.estado == EstadoCalendario.ACTIVO
            for entrega in calendario.entregas
            if entrega.fecha == fecha_entrega and entrega.estado == EstadoEntrega.PROGRAMADA
        ]
        entregas.sort(key=lambda e: (str(e.paciente_id), str(e.entrega_id)))
        return cls(fecha_entrega=fecha_entrega, entregas=tuple(entregas), confirmado_en=confirmado_en)
