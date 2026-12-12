"""Reacciones de catering a eventos de otros servicios, contra el repositorio en memoria (sin BD)."""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from catering.application.reloj import Reloj
from catering.domain.model import EstadoCalendario, EstadoEntrega
from catering.domain.model.eventos import (
    CalendarioEntregaCancelado,
    CalendarioEntregaCreado,
    CalendarioRechazado,
    DiaReposicionAgregado,
)
from catering.infrastructure.messaging.manejadores import (
    DIRECCION_PROVISIONAL,
    MANEJADORES,
    REACCIONES,
    cancelar_calendario,
    completar_calendario,
    contrato_anulado,
    incidencia_entrega_registrada,
    plan_nutricional_cancelado,
    plan_nutricional_creado,
    plan_nutricional_finalizado,
    servicio_contratado,
)
from catering.infrastructure.persistence.calendario_repository_mock import (
    InMemoryCalendarioRepository,
)
from tests.conftest import FECHA_SOLICITUD_VALIDA


class RelojFijo(Reloj):
    """Reloj al mediodía de La Paz del día dado (D7)."""

    def __init__(self, hoy: date) -> None:
        self._hoy = hoy

    def ahora(self) -> datetime:
        return datetime(self._hoy.year, self._hoy.month, self._hoy.day, 12, tzinfo=timezone(timedelta(hours=-4)))


@pytest.fixture
def repo() -> InMemoryCalendarioRepository:
    return InMemoryCalendarioRepository()


def _contrato(paciente_id, tipo: str = "CATERING", contrato_id=None, **cambios) -> dict:
    # Forma de ServicioContratadoIntegrationEvent (.NET, camelCase)
    return {
        "contratoId": str(contrato_id or uuid4()),
        "pacienteId": str(paciente_id),
        "pacienteNombre": "Ana Pérez",
        "nroIdentificacion": "1234567",
        "tipoServicio": tipo,
        "duracionDias": 15,
        "fechaInicio": "2026-01-01",
    } | cambios


def _anulacion(paciente_id, contrato_id, tipo: str = "CATERING") -> dict:
    # Forma de ContratoAnuladoIntegrationEvent (.NET, camelCase; ESTADO §5.1)
    return {
        "contratoId": str(contrato_id),
        "pacienteId": str(paciente_id),
        "tipoServicio": tipo,
        "motivoCodigo": "CALENDARIO_RECHAZADO",
        "motivo": "La duración del calendario debe ser de 15 o 30 días.",
        "fechaAnulacion": "2026-01-01T10:00:00-04:00",
    }


async def _calendario_contratado(repo, paciente_id):
    await servicio_contratado(repo, _contrato(paciente_id))
    return await repo.obtener_por_paciente(paciente_id)


def test_el_servicio_escucha_los_eventos_acordados_por_el_grupo():
    # Act / Assert
    assert set(MANEJADORES) == set(REACCIONES) == {
        "servicio.contratado",
        "contrato.cancelado",
        "contrato.completado",
        "contrato.anulado",
        "plan_nutricional.creado",
        "plan_nutricional.cancelado",
        "plan_nutricional.finalizado",
        "incidencia_entrega.registrada",
    }


async def test_servicio_contratado_de_catering_crea_el_calendario_del_periodo(repo):
    # Arrange
    paciente_id = uuid4()

    # Act
    calendario = await _calendario_contratado(repo, paciente_id)

    # Assert
    assert calendario.fecha_inicio == date(2026, 1, 1)
    assert calendario.fecha_fin == date(2026, 1, 15)
    assert calendario.total_dias == 15
    assert calendario.entregas[0].direccion == DIRECCION_PROVISIONAL
    assert [type(e) for e in calendario.eventos] == [CalendarioEntregaCreado]


async def test_servicio_contratado_con_calendario_activo_publica_rechazo_por_solapamiento(repo):
    """Saga de contratación: nunca falla en silencio; la saga recibe calendario.rechazado."""
    # Arrange
    paciente_id = uuid4()
    primero = await _calendario_contratado(repo, paciente_id)
    contrato_id = uuid4()

    # Act
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))

    # Assert
    assert await repo.obtener_por_paciente(paciente_id) is primero
    assert await repo.obtener_por_contrato(contrato_id) is None
    [rechazo] = repo.rechazos_de(contrato_id)
    assert (rechazo.paciente_id, rechazo.motivo_codigo) == (paciente_id, "CALENDARIO_SOLAPADO")


async def test_servicio_contratado_guarda_el_contrato_en_el_calendario(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()

    # Act
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))

    # Assert
    calendario = await repo.obtener_por_contrato(contrato_id)
    assert calendario.contrato_id == contrato_id
    assert calendario.paciente_id == paciente_id


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"duracionDias": 20}, "DURACION_INVALIDA"),
        ({"duracionDias": 0}, "DURACION_INVALIDA"),
        # Solo un entero JSON; ni texto, ni decimales, ni booleanos.
        ({"duracionDias": "15"}, "DURACION_INVALIDA"),
        ({"duracionDias": 15.7}, "DURACION_INVALIDA"),
        ({"duracionDias": 15.0}, "DURACION_INVALIDA"),
        ({"duracionDias": True}, "DURACION_INVALIDA"),
        # Fechas fuera del rango del dominio, sin desbordar timedelta.
        ({"fechaInicio": "9999-12-31"}, "FECHA_FUERA_DEL_RANGO_ADMITIDO"),
        ({"fechaInicio": "1999-12-31"}, "FECHA_FUERA_DEL_RANGO_ADMITIDO"),
        ({"duracionDias": "quince"}, "DURACION_INVALIDA"),
        ({"fechaInicio": "2026-02-30"}, "FECHA_INICIO_ILEGIBLE"),
        ({"fechaInicio": "no-es-fecha"}, "FECHA_INICIO_ILEGIBLE"),
    ],
)
async def test_servicio_contratado_que_no_permite_crear_el_calendario_publica_rechazo(
    repo, cambios, codigo
):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()

    # Act
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id, **cambios))

    # Assert
    assert await repo.obtener_por_paciente(paciente_id) is None
    [rechazo] = repo.rechazos_de(contrato_id)
    assert rechazo == CalendarioRechazado(
        contrato_id=contrato_id,
        paciente_id=paciente_id,
        motivo_codigo=codigo,
        motivo=rechazo.motivo,
        ocurrido_en=rechazo.ocurrido_en,
    )
    assert rechazo.motivo


async def test_servicio_contratado_repetido_para_el_mismo_contrato_no_hace_nada(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))
    primero = await repo.obtener_por_contrato(contrato_id)

    # Act
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))

    # Assert
    assert await repo.obtener_por_contrato(contrato_id) is primero
    assert repo.rechazos_de(contrato_id) == []


async def test_servicio_contratado_sin_contrato_id_incumple_el_contrato(repo):
    # Arrange
    payload = _contrato(uuid4())
    del payload["contratoId"]

    # Act / Assert
    with pytest.raises(KeyError):
        await servicio_contratado(repo, payload)


async def test_contrato_anulado_descarta_el_calendario_del_contrato(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))

    # Act
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id))

    # Assert
    calendario = await repo.obtener_por_contrato(contrato_id)
    assert calendario.estado is EstadoCalendario.DESCARTADO
    assert all(e.estado is EstadoEntrega.CANCELADA for e in calendario.entregas)
    assert await repo.obtener_por_paciente(paciente_id) is None


async def test_contrato_anulado_dos_veces_es_idempotente(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id))

    # Act
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id))

    # Assert
    calendario = await repo.obtener_por_contrato(contrato_id)
    assert calendario.estado is EstadoCalendario.DESCARTADO


async def test_contrato_anulado_sin_calendario_creado_no_hace_nada(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()

    # Act
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id))

    # Assert
    assert await repo.obtener_por_contrato(contrato_id) is None


async def test_contrato_anulado_antes_del_servicio_contratado_rechaza_el_calendario(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id))

    # Act
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))

    # Assert
    assert await repo.obtener_por_contrato(contrato_id) is None
    assert await repo.obtener_por_paciente(paciente_id) is None
    [rechazo] = repo.rechazos_de(contrato_id)
    assert rechazo.motivo_codigo == "CONTRATO_ANULADO"
    assert rechazo.paciente_id == paciente_id
    assert rechazo.motivo


async def test_contrato_anulado_sin_calendario_queda_registrado(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()

    # Act
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id))

    # Assert
    assert await repo.contrato_esta_anulado(contrato_id) is True
    assert await repo.contrato_esta_anulado(uuid4()) is False


@pytest.mark.parametrize(
    "cerrar",
    [lambda c: c.cancelar_calendario(FECHA_SOLICITUD_VALIDA), lambda c: c.completar_calendario()],
    ids=["cancelado", "completado"],
)
async def test_contrato_anulado_sobre_un_calendario_cerrado_no_hace_nada(repo, cerrar):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))
    calendario = await repo.obtener_por_contrato(contrato_id)
    cerrar(calendario)
    estado_previo = calendario.estado

    # Act
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id))

    # Assert
    assert (await repo.obtener_por_contrato(contrato_id)).estado is estado_previo


async def test_servicio_contratado_crea_las_entregas_con_la_direccion_pendiente(repo):
    # Arrange
    paciente_id = uuid4()

    # Act
    calendario = await _calendario_contratado(repo, paciente_id)

    # Assert
    assert DIRECCION_PROVISIONAL.pendiente is True
    assert all(e.direccion.pendiente for e in calendario.entregas)


async def test_contrato_anulado_que_no_es_de_catering_se_ignora(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id))

    # Act
    await contrato_anulado(repo, _anulacion(paciente_id, contrato_id, tipo="ASESORAMIENTO"))

    # Assert
    calendario = await repo.obtener_por_contrato(contrato_id)
    assert calendario.estado is EstadoCalendario.ACTIVO


@pytest.mark.parametrize("reaccion", [servicio_contratado, cancelar_calendario, completar_calendario])
async def test_contrato_que_no_es_de_catering_se_ignora(repo, reaccion):
    # Arrange
    paciente_id = uuid4()

    # Act
    await reaccion(repo, _contrato(paciente_id, tipo="ASESORAMIENTO"))

    # Assert
    assert await repo.obtener_por_paciente(paciente_id) is None


async def test_plan_nutricional_creado_se_vincula_al_calendario_activo(repo):
    # Arrange
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)
    plan_id = uuid4()

    # Act
    await plan_nutricional_creado(repo, {"plan_id": str(plan_id), "paciente_id": str(paciente_id)})

    # Assert
    assert calendario.plan_nutricional_id == plan_id


async def test_plan_de_paciente_sin_calendario_se_ignora(repo):
    # Act / Assert — no lanza: el paciente puede no haber contratado catering
    await plan_nutricional_creado(repo, {"plan_id": str(uuid4()), "paciente_id": str(uuid4())})


async def test_contrato_cancelado_cancela_el_calendario_y_anota_su_evento(repo):
    # Arrange
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)
    calendario.extraer_eventos()

    # Act
    await cancelar_calendario(repo, _contrato(paciente_id))

    # Assert
    assert calendario.estado == EstadoCalendario.CANCELADO
    assert [type(e) for e in calendario.eventos] == [CalendarioEntregaCancelado]


async def test_contrato_cancelado_respeta_los_dos_dias_con_el_hoy_del_reloj(repo):
    # Arrange — R-5: el contrato empieza el 1/1 y se cancela el 3/1; el 3 y el 4 ya pueden
    # estar en producción por el corte D-1, así que se entregan igual
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)
    calendario.extraer_eventos()

    # Act
    await cancelar_calendario(repo, _contrato(paciente_id), reloj=RelojFijo(date(2026, 1, 3)))

    # Assert
    canceladas = [e.fecha for e in calendario.entregas if e.estado is EstadoEntrega.CANCELADA]
    assert canceladas[0] == date(2026, 1, 5)
    [evento] = calendario.eventos
    assert evento.fechas_canceladas == tuple(canceladas)


async def test_contrato_sin_tipo_de_servicio_no_toca_el_calendario(repo):
    # Arrange
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)
    payload = _contrato(paciente_id)
    del payload["tipoServicio"]

    # Act
    await cancelar_calendario(repo, payload)
    await completar_calendario(repo, payload)

    # Assert
    assert calendario.estado == EstadoCalendario.ACTIVO


@pytest.mark.parametrize("reaccion", [plan_nutricional_cancelado, plan_nutricional_finalizado])
async def test_cierre_del_plan_desvincula_el_plan_sin_cerrar_el_calendario(repo, reaccion):
    # Arrange — D4: the contract, not the plan, governs the calendar lifecycle
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)
    plan_id = uuid4()
    await plan_nutricional_creado(repo, {"plan_id": str(plan_id), "paciente_id": str(paciente_id)})
    calendario.extraer_eventos()

    # Act
    await reaccion(repo, {"plan_id": str(plan_id), "paciente_id": str(paciente_id)})

    # Assert
    assert calendario.estado == EstadoCalendario.ACTIVO
    assert calendario.plan_nutricional_id is None
    assert all(e.plan_nutricional_id is None for e in calendario.entregas)
    assert calendario.eventos == []


@pytest.mark.parametrize("reaccion", [plan_nutricional_cancelado, plan_nutricional_finalizado])
async def test_cierre_del_plan_en_camel_case_desvincula_el_plan(repo, reaccion):
    # Arrange — M7: el consumidor tolera camelCase y snake_case
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)
    plan_id = uuid4()
    await plan_nutricional_creado(repo, {"plan_id": str(plan_id), "paciente_id": str(paciente_id)})

    # Act
    await reaccion(repo, {"planId": str(plan_id), "pacienteId": str(paciente_id)})

    # Assert
    assert calendario.plan_nutricional_id is None
    assert all(e.plan_nutricional_id is None for e in calendario.entregas)


async def test_contrato_completado_completa_el_calendario(repo):
    # Arrange
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)

    # Act
    await completar_calendario(repo, _contrato(paciente_id))

    # Assert
    assert calendario.estado == EstadoCalendario.COMPLETADO


async def test_cancelacion_de_paciente_sin_calendario_se_ignora(repo):
    # Act / Assert
    await cancelar_calendario(repo, {"paciente_id": str(uuid4())})
    await completar_calendario(repo, {"paciente_id": str(uuid4())})


def _incidencia(paciente_id, motivo: str) -> dict:
    # Forma de IncidenciaEntregaRegistradaIntegrationEvent (ms-logistica-entrega, .NET camelCase)
    return {
        "rutaId": str(uuid4()),
        "paradaId": str(uuid4()),
        "paqueteId": str(uuid4()),
        "pacienteId": str(paciente_id),
        "pacienteNombre": "Ana Pérez",
        "contratoCateringId": str(uuid4()),
        "motivo": motivo,
        "descripcion": "Detalle de la incidencia",
        "fechaHora": "2026-01-05T10:00:00Z",
        "urlFoto": None,
    }


async def test_incidencia_imputable_a_la_empresa_agrega_un_dia_de_reposicion(repo):
    # Arrange
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)

    # Act
    await incidencia_entrega_registrada(repo, _incidencia(paciente_id, "PAQUETE_DANADO"))

    # Assert
    assert calendario.fecha_fin == date(2026, 1, 16)
    assert calendario.total_dias == 16
    assert calendario.entregas[-1].fecha == date(2026, 1, 16)
    [evento] = [e for e in calendario.eventos if isinstance(e, DiaReposicionAgregado)]
    assert (evento.fecha_entrega, evento.motivo) == (date(2026, 1, 16), "PAQUETE_DANADO")


async def test_incidencia_atribuible_al_paciente_no_repone(repo):
    # Arrange
    paciente_id = uuid4()
    calendario = await _calendario_contratado(repo, paciente_id)

    # Act
    await incidencia_entrega_registrada(repo, _incidencia(paciente_id, "PACIENTE_AUSENTE"))

    # Assert
    assert calendario.fecha_fin == date(2026, 1, 15)
    assert calendario.total_dias == 15


async def test_plan_creado_antes_que_el_calendario_se_vincula_al_crearlo(repo):
    # Arrange: ms-contratos exige el plan antes de contratar catering (C2), así que
    # plan_nutricional.creado llega primero.
    paciente_id = uuid4()
    plan_id = uuid4()
    await plan_nutricional_creado(repo, {"plan_id": str(plan_id), "paciente_id": str(paciente_id)})

    # Act
    calendario = await _calendario_contratado(repo, paciente_id)

    # Assert
    assert calendario.plan_nutricional_id == plan_id
    assert all(e.plan_nutricional_id == plan_id for e in calendario.entregas)


async def test_plan_cancelado_antes_del_contrato_no_se_vincula(repo):
    # Arrange
    paciente_id = uuid4()
    await plan_nutricional_creado(repo, {"plan_id": str(uuid4()), "paciente_id": str(paciente_id)})
    await plan_nutricional_cancelado(repo, {"plan_id": str(uuid4()), "paciente_id": str(paciente_id)})

    # Act
    calendario = await _calendario_contratado(repo, paciente_id)

    # Assert
    assert calendario.plan_nutricional_id is None


async def test_servicio_contratado_con_fecha_ilegible_conserva_el_motivo_original(repo):
    # Arrange — el texto de este motivo viaja en calendario.rechazado y no cambia
    paciente_id, contrato_id = uuid4(), uuid4()

    # Act
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id, fechaInicio="no-es-fecha"))

    # Assert
    [rechazo] = repo.rechazos_de(contrato_id)
    assert rechazo.motivo.startswith("La fecha de inicio no es una fecha válida (")


async def test_servicio_contratado_fuera_del_rango_explica_el_rango(repo):
    # Arrange
    paciente_id, contrato_id = uuid4(), uuid4()

    # Act
    await servicio_contratado(repo, _contrato(paciente_id, contrato_id=contrato_id, fechaInicio="9999-12-31"))

    # Assert
    [rechazo] = repo.rechazos_de(contrato_id)
    assert rechazo.motivo == "La fecha 9999-12-31 está fuera del rango admitido (2000-01-01 a 2099-12-31)."
