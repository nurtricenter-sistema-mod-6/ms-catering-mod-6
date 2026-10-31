"""Reacciones de BC4 a los eventos de otros microservicios (ver docx, sección 5.2).

- servicio.contratado (CATERING): crea el calendario de entregas del período contratado.
- contrato.cancelado (CATERING): cancela el calendario activo.
- contrato.completado (CATERING): completa el calendario activo.
- plan_nutricional.creado: vincula el plan al calendario activo del paciente.
- plan_nutricional.finalizado / plan_nutricional.cancelado: desvincula el plan; el calendario
  sigue activo porque su ciclo de vida lo rige el contrato (REGLAS-MINIMAS D4).

Cada reacción trabaja contra el puerto del dominio y pasa por el agregado, así que también
genera sus propios eventos (p. ej. calendario.cancelado) vía outbox, en la misma transacción.
"""
import logging
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from catering.domain.model import CalendarioEntrega, DireccionEntrega
from catering.domain.repositories import CalendarioEntregaRepository
from catering.infrastructure.messaging.consumidor import Manejador, campo
from catering.infrastructure.persistence.calendario_repository_impl import (
    CalendarioEntregaRepositoryImpl,
)

logger = logging.getLogger(__name__)

Reaccion = Callable[[CalendarioEntregaRepository, dict], Awaitable[None]]

_CATERING = "CATERING"
# El contrato no trae dirección: el calendario nace con una provisional que el paciente cambia.
DIRECCION_PROVISIONAL = DireccionEntrega(
    direccion="Por definir",
    referencia="El paciente define la dirección desde su calendario",
)


def _es_catering(payload: dict) -> bool:
    # Solo los eventos de contrato rigen el calendario, y siempre traen el tipo de servicio.
    tipo = payload.get("tipoServicio", payload.get("tipo_servicio"))
    return tipo == _CATERING


def _paciente_id(payload: dict) -> UUID:
    return UUID(str(campo(payload, "pacienteId", "paciente_id")))


async def _calendario_activo(
    repo: CalendarioEntregaRepository, payload: dict
) -> CalendarioEntrega | None:
    calendario = await repo.obtener_por_paciente(_paciente_id(payload))
    if calendario is None:
        logger.info("Paciente %s sin calendario activo; nada que hacer", _paciente_id(payload))
    return calendario


async def servicio_contratado(repo: CalendarioEntregaRepository, payload: dict) -> None:
    if not _es_catering(payload):
        return
    existente = await _calendario_activo(repo, payload)
    if existente is not None:
        logger.info("El paciente ya tiene el calendario activo %s; no se crea otro", existente.id)
        return
    fecha_inicio = date.fromisoformat(str(campo(payload, "fechaInicio", "fecha_inicio"))[:10])
    duracion = int(campo(payload, "duracionDias", "duracion_dias"))
    calendario = CalendarioEntrega.crear(
        paciente_id=_paciente_id(payload),
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_inicio + timedelta(days=duracion - 1),
        direccion_default=DIRECCION_PROVISIONAL,
        # El plan se crea antes de contratar el catering (C2 de ms-contratos): ya lo conocemos.
        plan_nutricional_id=await repo.plan_nutricional_vigente(_paciente_id(payload)),
    )
    await repo.guardar(calendario)
    logger.info("Calendario %s creado por contrato de catering", calendario.id)


async def plan_nutricional_creado(repo: CalendarioEntregaRepository, payload: dict) -> None:
    plan_id = UUID(str(campo(payload, "plan_id", "planId")))
    # Se recuerda siempre: lo normal es que el calendario todavía no exista.
    await repo.recordar_plan_nutricional(_paciente_id(payload), plan_id)
    calendario = await _calendario_activo(repo, payload)
    if calendario is None:
        return
    calendario.vincular_plan_nutricional(plan_id)
    await repo.guardar(calendario)


async def desvincular_plan(repo: CalendarioEntregaRepository, payload: dict) -> None:
    # El plan cerrado (finalizado o cancelado) solo se desvincula: el calendario lo rige el contrato.
    await repo.olvidar_plan_nutricional(_paciente_id(payload))
    calendario = await _calendario_activo(repo, payload)
    if calendario is None:
        return
    calendario.desvincular_plan_nutricional(UUID(str(campo(payload, "plan_id"))))
    await repo.guardar(calendario)


plan_nutricional_cancelado = desvincular_plan
plan_nutricional_finalizado = desvincular_plan


async def cancelar_calendario(repo: CalendarioEntregaRepository, payload: dict) -> None:
    if not _es_catering(payload):
        return
    calendario = await _calendario_activo(repo, payload)
    if calendario is None:
        return
    calendario.cancelar_calendario()
    await repo.guardar(calendario)


async def completar_calendario(repo: CalendarioEntregaRepository, payload: dict) -> None:
    if not _es_catering(payload):
        return
    calendario = await _calendario_activo(repo, payload)
    if calendario is None:
        return
    calendario.completar_calendario()
    await repo.guardar(calendario)


# Motivos de incidencia (ms-logistica-entrega) que son responsabilidad de la empresa: el
# paciente no recibió su alimentación por una falla propia y se le repone un día.
MOTIVOS_IMPUTABLES_A_LA_EMPRESA = frozenset({"PAQUETE_DANADO"})


async def incidencia_entrega_registrada(repo: CalendarioEntregaRepository, payload: dict) -> None:
    motivo = str(campo(payload, "motivo"))
    if motivo not in MOTIVOS_IMPUTABLES_A_LA_EMPRESA:
        logger.info("Incidencia %s no imputable a la empresa; sin reposición", motivo)
        return
    calendario = await _calendario_activo(repo, payload)
    if calendario is None:
        return
    reposicion = calendario.agregar_dia_reposicion()
    await repo.guardar(calendario)
    logger.info("Día de reposición %s agregado al calendario %s (%s)", reposicion.fecha, calendario.id, motivo)


REACCIONES: dict[str, Reaccion] = {
    "servicio.contratado": servicio_contratado,
    "contrato.cancelado": cancelar_calendario,
    "contrato.completado": completar_calendario,
    "plan_nutricional.creado": plan_nutricional_creado,
    "plan_nutricional.cancelado": plan_nutricional_cancelado,
    "plan_nutricional.finalizado": plan_nutricional_finalizado,
    "incidencia_entrega.registrada": incidencia_entrega_registrada,
}


def _con_repositorio(reaccion: Reaccion) -> Manejador:
    """Adapta una reacción al consumidor: el repositorio usa la sesión de la transacción del mensaje."""

    async def manejador(session: AsyncSession, payload: dict) -> None:
        await reaccion(CalendarioEntregaRepositoryImpl(session), payload)

    return manejador


MANEJADORES: dict[str, Manejador] = {rk: _con_repositorio(r) for rk, r in REACCIONES.items()}
