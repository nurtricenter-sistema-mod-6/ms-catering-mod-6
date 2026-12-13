"""Reacciones de BC4 a los eventos de otros microservicios.

- servicio.contratado (CATERING): crea el calendario del período contratado y responde a la saga de
  ms-contratos: `calendario.creado` con `contrato_id`, o `calendario.rechazado` si no se puede
  (DURACION_INVALIDA, FECHAS_INVALIDAS, FECHA_FUERA_DEL_RANGO_ADMITIDO, FECHA_INICIO_ILEGIBLE,
  CALENDARIO_SOLAPADO, CONTRATO_ANULADO). Nunca falla en silencio.
- contrato.anulado (CATERING): descarta el calendario del contrato si llegó a crearse (idempotente).
- contrato.cancelado (CATERING): cancela el calendario activo desde hoy + 2 días (regla de
  anticipación); hoy y mañana se entregan igual.
- contrato.completado (CATERING): completa el calendario activo.
- plan_nutricional.creado: vincula el plan al calendario activo del paciente.
- plan_nutricional.finalizado / plan_nutricional.cancelado: desvincula el plan; el calendario
  sigue activo porque su ciclo de vida lo rige el contrato (D4).

Cada reacción trabaja contra el puerto del dominio y pasa por el agregado, así que también
genera sus propios eventos (p. ej. calendario.cancelado) vía outbox, en la misma transacción.
"""
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from catering.application.reloj import Reloj
from catering.domain.exceptions import (
    CalendarioSolapadoError,
    CateringDomainError,
    ContratoAnuladoError,
    DuracionInvalidaError,
    FechaFueraDelRangoAdmitidoError,
    FechaInicioIlegibleError,
    FechasInvalidasError,
)
from catering.domain.model import CalendarioEntrega, DireccionEntrega, EstadoCalendario
from catering.domain.model.eventos import CalendarioRechazado
from catering.domain.repositories import CalendarioEntregaRepository
from catering.infrastructure.messaging.consumidor import Manejador, campo
from catering.infrastructure.persistence.calendario_repository_impl import (
    CalendarioEntregaRepositoryImpl,
)
from catering.infrastructure.reloj import RelojSistema

logger = logging.getLogger(__name__)

Reaccion = Callable[[CalendarioEntregaRepository, dict], Awaitable[None]]

_CATERING = "CATERING"
# El contrato no trae dirección: el calendario nace con la dirección pendiente (D6)
# y el paciente la define desde su calendario.
DIRECCION_PROVISIONAL = DireccionEntrega.pendiente_de_definir()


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


def _contrato_id(payload: dict) -> UUID:
    return UUID(str(campo(payload, "contratoId", "contrato_id")))


def _leer_periodo(payload: dict) -> tuple[date, int]:
    """Fecha de inicio y duración del contrato, traducidas a las reglas de creación.

    Una fecha ilegible o una duración que no es un entero no impiden responder a la saga: el
    contrato y el paciente sí se leyeron, así que se rechaza con su código en vez de ir a la DLQ.
    """
    try:
        fecha_inicio = date.fromisoformat(str(campo(payload, "fechaInicio", "fecha_inicio"))[:10])
    except ValueError as error:
        raise FechaInicioIlegibleError(str(error)) from error
    duracion = campo(payload, "duracionDias", "duracion_dias")
    # Solo un entero JSON: `int()` aceptaría "15", 15.7 (→ 15) y True (→ 1).
    if type(duracion) is not int:
        raise DuracionInvalidaError()
    return fecha_inicio, duracion


async def _rechazar(
    repo: CalendarioEntregaRepository, contrato_id: UUID, paciente_id: UUID, error: CateringDomainError
) -> None:
    await repo.registrar_rechazo(
        CalendarioRechazado(
            contrato_id=contrato_id,
            paciente_id=paciente_id,
            motivo_codigo=error.codigo,
            motivo=str(error),
        )
    )
    logger.info("Calendario rechazado para el contrato %s: %s", contrato_id, error.codigo)


async def servicio_contratado(repo: CalendarioEntregaRepository, payload: dict) -> None:
    if not _es_catering(payload):
        return
    # Sin contrato o sin paciente no hay a quién responder: incumple el contrato (KeyError → DLQ).
    contrato_id = _contrato_id(payload)
    paciente_id = _paciente_id(payload)
    if await repo.obtener_por_contrato(contrato_id) is not None:
        logger.info("El contrato %s ya tiene calendario; servicio.contratado repetido", contrato_id)
        return
    if await repo.contrato_esta_anulado(contrato_id):
        await _rechazar(repo, contrato_id, paciente_id, ContratoAnuladoError(contrato_id))
        return
    try:
        fecha_inicio, duracion = _leer_periodo(payload)
        calendario = CalendarioEntrega.crear_para_contrato(
            contrato_id=contrato_id,
            paciente_id=paciente_id,
            fecha_inicio=fecha_inicio,
            duracion_dias=duracion,
            direccion_default=DIRECCION_PROVISIONAL,
            # El plan se crea antes de contratar el catering (C2 de ms-contratos): ya lo conocemos.
            plan_nutricional_id=await repo.plan_nutricional_vigente(paciente_id),
            calendario_activo_del_paciente=await repo.obtener_por_paciente(paciente_id),
        )
    except (
        DuracionInvalidaError,
        FechasInvalidasError,
        FechaFueraDelRangoAdmitidoError,
        FechaInicioIlegibleError,
        CalendarioSolapadoError,
    ) as error:
        await _rechazar(repo, contrato_id, paciente_id, error)
        return
    await repo.guardar(calendario)
    logger.info("Calendario %s creado por el contrato %s", calendario.id, contrato_id)


async def contrato_anulado(repo: CalendarioEntregaRepository, payload: dict) -> None:
    """Compensación de la saga. El calendario, si llegó a crearse, queda DESCARTADO."""
    if not _es_catering(payload):
        return
    contrato_id = _contrato_id(payload)
    calendario = await repo.obtener_por_contrato(contrato_id)
    if calendario is None:
        # La anulación llegó antes; la contratación posterior se rechazará.
        await repo.registrar_contrato_anulado(contrato_id, _paciente_id(payload))
        logger.info("Contrato %s anulado antes de crear su calendario; queda registrado", contrato_id)
        return
    if calendario.estado in (EstadoCalendario.CANCELADO, EstadoCalendario.COMPLETADO):
        # Un calendario ya cerrado no se descarta; el mensaje es válido (M6).
        logger.info(
            "Contrato %s anulado con el calendario %s ya %s; no hay nada que descartar",
            contrato_id, calendario.id, calendario.estado.value,
        )
        return
    calendario.descartar()
    await repo.guardar(calendario)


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
    # M7: se tolera camelCase y snake_case, igual que en plan_nutricional_creado.
    calendario.desvincular_plan_nutricional(UUID(str(campo(payload, "plan_id", "planId"))))
    await repo.guardar(calendario)


plan_nutricional_cancelado = desvincular_plan
plan_nutricional_finalizado = desvincular_plan


async def cancelar_calendario(
    repo: CalendarioEntregaRepository, payload: dict, reloj: Reloj | None = None
) -> None:
    if not _es_catering(payload):
        return
    calendario = await _calendario_activo(repo, payload)
    if calendario is None:
        return
    # El "hoy" es el de procesamiento, no `fechaCancelacion`: si el mensaje llega tarde, solo se
    # cancelan las fechas cuyo corte D-1 todavía no ocurrió (R-5).
    calendario.cancelar_calendario((reloj or RelojSistema()).hoy_negocio())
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
    reposicion = calendario.agregar_dia_reposicion(motivo=motivo)
    await repo.guardar(calendario)
    logger.info("Día de reposición %s agregado al calendario %s (%s)", reposicion.fecha, calendario.id, motivo)


REACCIONES: dict[str, Reaccion] = {
    "servicio.contratado": servicio_contratado,
    "contrato.cancelado": cancelar_calendario,
    "contrato.completado": completar_calendario,
    "contrato.anulado": contrato_anulado,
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
