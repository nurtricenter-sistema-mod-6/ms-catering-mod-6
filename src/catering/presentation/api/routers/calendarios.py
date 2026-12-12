from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from catering.application.commands import (
    AsignarDireccionHabitualADiaCommand,
    CambiarDireccionEntregaCommand,
    CancelarCalendarioCommand,
    CrearCalendarioCommand,
    DireccionData,
    MarcarDiaSinEntregaCommand,
    RegistrarDireccionHabitualCommand,
)
from catering.application.queries import (
    ListarCalendariosActivosQuery,
    ObtenerCalendarioPacienteQuery,
    ObtenerCalendarioPorIdQuery,
    ObtenerEntregasDeFechaQuery,
    VerificarPuedeModificarQuery,
)
from catering.application.use_cases import (
    AsignarDireccionHabitualADiaUseCase,
    CambiarDireccionEntregaUseCase,
    CancelarCalendarioUseCase,
    CrearCalendarioUseCase,
    ListarCalendariosActivosHandler,
    MarcarDiaSinEntregaUseCase,
    ObtenerCalendarioPacienteHandler,
    ObtenerCalendarioPorIdHandler,
    ObtenerEntregasDeFechaHandler,
    RegistrarDireccionHabitualUseCase,
    VerificarPuedeModificarHandler,
)
from catering.application.reloj import Reloj
from catering.domain.exceptions import CalendarioNoEncontradoError, PacienteSinCalendarioActivoError
from catering.domain.model import CalendarioEntrega
from catering.domain.repositories import CalendarioEntregaRepository
from catering.domain.services import ValidadorCambioCalendarioService
from catering.infrastructure.persistence import CalendarioEntregaRepositoryImpl, get_db_session
from catering.infrastructure.reloj import RelojSistema
from catering.presentation.api.schemas import (
    AsignarDireccionHabitualRequest,
    CalendarioResponse,
    CambiarDireccionRequest,
    CrearCalendarioRequest,
    DireccionHabitualResponse,
    EntregaResponse,
    MarcarSinEntregaRequest,
    RegistrarDireccionHabitualRequest,
    VerificarModificacionResponse,
    calendario_to_response,
)
from catering.presentation.api.schemas.mappers import (
    direccion_habitual_to_response,
    entrega_to_response,
)
from catering.presentation.api.security import (
    paciente_del_token,
    proteger,
    usuario_actual,
    verificar_pertenencia,
)

router = APIRouter(prefix="/calendarios", tags=["calendarios"])

# Operaciones de operación/administración: no las hace el paciente.
_solo_admin = [Depends(proteger(lectura=("admin",), escritura=("admin",)))]


async def _get_repo(
    # scope="function": el commit de `get_db_session` ocurre ANTES de enviar la respuesta. Con el
    # scope por defecto ("request"), si PostgreSQL rechazara el commit el cliente ya habría
    # recibido un 200 de algo que no se guardó.
    session: AsyncSession = Depends(get_db_session, scope="function"),
) -> CalendarioEntregaRepository:
    return CalendarioEntregaRepositoryImpl(session)


def _get_validador_service() -> ValidadorCambioCalendarioService:
    return ValidadorCambioCalendarioService()


def _get_reloj() -> Reloj:
    """D7: el "hoy" de la regla de 2 días es el de America/La_Paz. Los tests lo sustituyen."""
    return RelojSistema()


async def _cargar_calendario(
    calendario_id: UUID, repo: CalendarioEntregaRepository, usuario: dict | None
) -> CalendarioEntrega:
    """Carga el calendario y aplica la pertenencia (S4) en el orden acordado.

    Token de paciente sin `paciente_id` válido → 403; calendario inexistente → 400 `CALENDARIO_NO_ENCONTRADO`;
    calendario de otro paciente → 403. El personal (admin, nutricionista) no se restringe.
    """
    paciente_del_token(usuario)
    handler = ObtenerCalendarioPorIdHandler(repo)
    calendario = await handler.ejecutar(ObtenerCalendarioPorIdQuery(calendario_id=calendario_id))
    if calendario is None:
        raise CalendarioNoEncontradoError(calendario_id)
    verificar_pertenencia(usuario, calendario.paciente_id)
    return calendario


async def _calendario_como_su_get(
    calendario_id: UUID, repo: CalendarioEntregaRepository
) -> CalendarioResponse:
    """A5: toda escritura responde 200 con el calendario tal como lo devuelve su GET.

    Se relee después del comando: las fechas de auditoría (D8) las fija el flush.
    """
    calendario = await repo.obtener_por_id(calendario_id)
    if calendario is None:
        raise CalendarioNoEncontradoError(calendario_id)
    return calendario_to_response(calendario)


async def _exigir_pertenencia(
    calendario_id: UUID, repo: CalendarioEntregaRepository, usuario: dict | None
) -> None:
    """Antes de un comando: si quien llama es un paciente, el calendario debe ser suyo."""
    if paciente_del_token(usuario) is not None:
        await _cargar_calendario(calendario_id, repo, usuario)


# ── Calendarios ────────────────────────────────────────────────────────────────

@router.post("", response_model=CalendarioResponse, dependencies=_solo_admin)
async def crear_calendario(
    body: CrearCalendarioRequest,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
):
    uc = CrearCalendarioUseCase(repo)
    cmd = CrearCalendarioCommand(
        paciente_id=body.paciente_id,
        fecha_inicio=body.fecha_inicio,
        fecha_fin=body.fecha_fin,
        direccion_inicial=DireccionData(
            direccion=body.direccion_inicial.direccion,
            referencia=body.direccion_inicial.referencia,
            zona=body.direccion_inicial.zona,
        ),
        plan_nutricional_id=body.plan_nutricional_id,
    )
    calendario = await uc.ejecutar(cmd)
    return await _calendario_como_su_get(calendario.id, repo)


@router.get("", response_model=list[CalendarioResponse], dependencies=_solo_admin)
async def listar_calendarios_activos(
    repo: CalendarioEntregaRepository = Depends(_get_repo),
):
    handler = ListarCalendariosActivosHandler(repo)
    calendarios = await handler.ejecutar(ListarCalendariosActivosQuery())
    return [calendario_to_response(c) for c in calendarios]


@router.get(
    "/entregas/fecha/{fecha}", response_model=list[CalendarioResponse], dependencies=_solo_admin
)
async def obtener_entregas_de_fecha(
    fecha: date,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
):
    handler = ObtenerEntregasDeFechaHandler(repo)
    calendarios = await handler.ejecutar(ObtenerEntregasDeFechaQuery(fecha=fecha))
    return [calendario_to_response(c) for c in calendarios]


@router.get("/verificar-modificacion", response_model=VerificarModificacionResponse)
async def verificar_modificacion(
    fecha_entrega: date,
    servicio: ValidadorCambioCalendarioService = Depends(_get_validador_service),
    reloj: Reloj = Depends(_get_reloj),
):
    # D7: la fecha de solicitud la fija el servidor, como en los PATCH; el cliente no
    # puede adelantar "hoy", así que la consulta y el comando responden igual sobre la regla.
    handler = VerificarPuedeModificarHandler(servicio)
    result = await handler.ejecutar(
        VerificarPuedeModificarQuery(
            fecha_entrega=fecha_entrega,
            fecha_solicitud=reloj.hoy_negocio(),
        )
    )
    return result


@router.get("/paciente/{paciente_id}", response_model=CalendarioResponse)
async def obtener_calendario_paciente(
    paciente_id: UUID,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    usuario: dict | None = Depends(usuario_actual),
):
    verificar_pertenencia(usuario, paciente_id)
    handler = ObtenerCalendarioPacienteHandler(repo)
    calendario = await handler.ejecutar(ObtenerCalendarioPacienteQuery(paciente_id=paciente_id))
    if calendario is None:
        raise PacienteSinCalendarioActivoError(paciente_id)
    return calendario_to_response(calendario)


@router.get("/{calendario_id}", response_model=CalendarioResponse)
async def obtener_calendario(
    calendario_id: UUID,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    usuario: dict | None = Depends(usuario_actual),
):
    calendario = await _cargar_calendario(calendario_id, repo, usuario)
    return calendario_to_response(calendario)


@router.delete("/{calendario_id}", response_model=CalendarioResponse, dependencies=_solo_admin)
async def cancelar_calendario(
    calendario_id: UUID,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    reloj: Reloj = Depends(_get_reloj),
):
    uc = CancelarCalendarioUseCase(repo)
    await uc.ejecutar(
        CancelarCalendarioCommand(calendario_id=calendario_id, fecha_solicitud=reloj.hoy_negocio())
    )
    # La cancelación es lógica: el calendario sigue existiendo, en estado CANCELADO.
    return await _calendario_como_su_get(calendario_id, repo)


# ── Entregas ───────────────────────────────────────────────────────────────────

@router.get("/{calendario_id}/entregas", response_model=list[EntregaResponse])
async def listar_entregas(
    calendario_id: UUID,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    usuario: dict | None = Depends(usuario_actual),
):
    calendario = await _cargar_calendario(calendario_id, repo, usuario)
    return [
        entrega_to_response(e)
        for e in calendario.entregas
    ]


@router.patch("/{calendario_id}/entregas/{fecha}/direccion", response_model=CalendarioResponse)
async def cambiar_direccion_entrega(
    calendario_id: UUID,
    fecha: date,
    body: CambiarDireccionRequest,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    reloj: Reloj = Depends(_get_reloj),
    usuario: dict | None = Depends(usuario_actual),
):
    await _exigir_pertenencia(calendario_id, repo, usuario)
    uc = CambiarDireccionEntregaUseCase(repo)
    cmd = CambiarDireccionEntregaCommand(
        calendario_id=calendario_id,
        fecha_entrega=fecha,
        nueva_direccion=DireccionData(
            direccion=body.nueva_direccion.direccion,
            referencia=body.nueva_direccion.referencia,
            zona=body.nueva_direccion.zona,
        ),
        fecha_solicitud=reloj.hoy_negocio(),
    )
    await uc.ejecutar(cmd)
    return await _calendario_como_su_get(calendario_id, repo)


@router.patch("/{calendario_id}/entregas/{fecha}/sin-entrega", response_model=CalendarioResponse)
async def marcar_sin_entrega(
    calendario_id: UUID,
    fecha: date,
    body: MarcarSinEntregaRequest,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    reloj: Reloj = Depends(_get_reloj),
    usuario: dict | None = Depends(usuario_actual),
):
    await _exigir_pertenencia(calendario_id, repo, usuario)
    uc = MarcarDiaSinEntregaUseCase(repo)
    cmd = MarcarDiaSinEntregaCommand(
        calendario_id=calendario_id,
        fecha=fecha,
        fecha_solicitud=reloj.hoy_negocio(),
        motivo=body.motivo,
    )
    await uc.ejecutar(cmd)
    return await _calendario_como_su_get(calendario_id, repo)


@router.patch(
    "/{calendario_id}/entregas/{fecha}/direccion-habitual", response_model=CalendarioResponse
)
async def asignar_direccion_habitual_a_dia(
    calendario_id: UUID,
    fecha: date,
    body: AsignarDireccionHabitualRequest,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    reloj: Reloj = Depends(_get_reloj),
    usuario: dict | None = Depends(usuario_actual),
):
    await _exigir_pertenencia(calendario_id, repo, usuario)
    uc = AsignarDireccionHabitualADiaUseCase(repo)
    cmd = AsignarDireccionHabitualADiaCommand(
        calendario_id=calendario_id,
        fecha_entrega=fecha,
        nombre_direccion=body.nombre_direccion,
        fecha_solicitud=reloj.hoy_negocio(),
    )
    await uc.ejecutar(cmd)
    return await _calendario_como_su_get(calendario_id, repo)


# ── Direcciones habituales ─────────────────────────────────────────────────────

@router.post("/{calendario_id}/direcciones", response_model=CalendarioResponse)
async def registrar_direccion_habitual(
    calendario_id: UUID,
    body: RegistrarDireccionHabitualRequest,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    usuario: dict | None = Depends(usuario_actual),
):
    await _exigir_pertenencia(calendario_id, repo, usuario)
    uc = RegistrarDireccionHabitualUseCase(repo)
    cmd = RegistrarDireccionHabitualCommand(
        calendario_id=calendario_id,
        nombre=body.nombre,
        direccion=DireccionData(
            direccion=body.direccion.direccion,
            referencia=body.direccion.referencia,
            zona=body.direccion.zona,
        ),
        es_principal=body.es_principal,
    )
    await uc.ejecutar(cmd)
    return await _calendario_como_su_get(calendario_id, repo)


@router.get("/{calendario_id}/direcciones", response_model=list[DireccionHabitualResponse])
async def listar_direcciones_habituales(
    calendario_id: UUID,
    repo: CalendarioEntregaRepository = Depends(_get_repo),
    usuario: dict | None = Depends(usuario_actual),
):
    calendario = await _cargar_calendario(calendario_id, repo, usuario)
    return [
        direccion_habitual_to_response(d)
        for d in calendario.direcciones_habituales
    ]
