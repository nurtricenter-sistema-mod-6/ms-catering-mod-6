from datetime import datetime

from catering.application.reloj import ZONA_NEGOCIO
from catering.domain.model import CalendarioEntrega
from catering.domain.model.direccion_habitual import DireccionHabitual
from catering.domain.model.entrega import Entrega
from catering.presentation.api.schemas.schemas import (
    CalendarioResponse,
    DireccionHabitualResponse,
    EntregaResponse,
)


def _en_la_paz(instante: datetime | None) -> datetime | None:
    # S23: se guardan como instante (timestamptz) y se devuelven en UTC-4 con "-04:00".
    return instante.astimezone(ZONA_NEGOCIO) if instante is not None else None


def entrega_to_response(e: Entrega) -> EntregaResponse:
    return EntregaResponse(
        id=e.id,
        fecha=e.fecha,
        estado=e.estado.value,
        direccion=e.direccion.direccion,
        referencia=e.direccion.referencia,
        zona=e.direccion.zona,
        tiene_etiqueta=e.tiene_etiqueta,
        direccion_pendiente=e.direccion.pendiente,
        fecha_creacion=_en_la_paz(e.fecha_creacion),
        fecha_modificacion=_en_la_paz(e.fecha_modificacion),
    )


def direccion_habitual_to_response(d: DireccionHabitual) -> DireccionHabitualResponse:
    return DireccionHabitualResponse(
        id=d.id,
        nombre=d.nombre,
        direccion=d.direccion.direccion,
        referencia=d.direccion.referencia,
        zona=d.direccion.zona,
        es_principal=d.es_principal,
        fecha_creacion=_en_la_paz(d.fecha_creacion),
        fecha_modificacion=_en_la_paz(d.fecha_modificacion),
    )


def calendario_to_response(calendario: CalendarioEntrega) -> CalendarioResponse:
    return CalendarioResponse(
        id=calendario.id,
        paciente_id=calendario.paciente_id,
        contrato_id=calendario.contrato_id,
        fecha_inicio=calendario.fecha_inicio,
        fecha_fin=calendario.fecha_fin,
        estado=calendario.estado.value,
        total_dias=calendario.total_dias,
        plan_nutricional_id=calendario.plan_nutricional_id,
        entregas=[entrega_to_response(e) for e in calendario.entregas],
        direcciones_habituales=[direccion_habitual_to_response(d) for d in calendario.direcciones_habituales],
        fecha_creacion=_en_la_paz(calendario.fecha_creacion),
        fecha_modificacion=_en_la_paz(calendario.fecha_modificacion),
    )
