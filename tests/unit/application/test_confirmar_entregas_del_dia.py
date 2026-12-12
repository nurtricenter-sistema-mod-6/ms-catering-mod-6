"""Corte D-1 (D7) — `entregas_del_dia.confirmadas` en la víspera, después de la hora de corte de La Paz."""
from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4

from catering.application.reloj import Reloj
from catering.application.use_cases.confirmar_entregas_del_dia import ConfirmarEntregasDelDiaUseCase
from catering.domain.model import EstadoCalendario
from catering.domain.model.corte import EntregasDelDiaConfirmadas

LA_PAZ = timezone(timedelta(hours=-4))
HORA_CORTE = time(18, 0)
MANANA = date(2026, 1, 6)


class RelojFijo(Reloj):
    def __init__(self, ahora: datetime) -> None:
        self._ahora = ahora

    def ahora(self) -> datetime:
        return self._ahora


def _uc(repo, ahora: datetime) -> ConfirmarEntregasDelDiaUseCase:
    return ConfirmarEntregasDelDiaUseCase(repo, RelojFijo(ahora), HORA_CORTE)


async def test_antes_de_la_hora_de_corte_con_el_corte_de_hoy_registrado_no_confirma_nada(
    calendario_repo_mock,
):
    # Arrange
    calendario_repo_mock.corte_registrado.return_value = True
    uc = _uc(calendario_repo_mock, datetime(2026, 1, 5, 17, 59, tzinfo=LA_PAZ))

    # Act
    confirmado = await uc.ejecutar()

    # Assert
    assert confirmado is False
    calendario_repo_mock.registrar_corte.assert_not_awaited()


async def test_despues_del_corte_confirma_las_entregas_de_manana(
    calendario_repo_mock, construir_calendario
):
    # Arrange
    calendario = construir_calendario()
    calendario_repo_mock.corte_registrado.return_value = False
    calendario_repo_mock.listar_con_entregas_en_fecha.return_value = [calendario]
    ahora = datetime(2026, 1, 5, 18, 0, tzinfo=LA_PAZ)
    uc = _uc(calendario_repo_mock, ahora)

    # Act
    confirmado = await uc.ejecutar()

    # Assert
    assert confirmado is True
    calendario_repo_mock.listar_con_entregas_en_fecha.assert_awaited_once_with(MANANA)
    [corte] = calendario_repo_mock.registrar_corte.await_args.args
    assert corte.fecha_entrega == MANANA
    assert corte.confirmado_en == ahora
    [entrega] = corte.entregas
    assert entrega.entrega_id == calendario.entregas[5].id
    assert entrega.numero_dia == 6
    assert entrega.calendario_id == calendario.id


async def test_hoy_se_calcula_en_la_paz_aunque_en_utc_ya_sea_otro_dia(
    calendario_repo_mock, construir_calendario
):
    # Arrange: 2026-01-05 23:30 en La Paz son las 03:30 UTC del 6 → mañana sigue siendo el 6.
    calendario_repo_mock.corte_registrado.return_value = False
    calendario_repo_mock.listar_con_entregas_en_fecha.return_value = [construir_calendario()]
    uc = _uc(calendario_repo_mock, datetime(2026, 1, 6, 3, 30, tzinfo=timezone.utc))

    # Act
    await uc.ejecutar()

    # Assert
    calendario_repo_mock.listar_con_entregas_en_fecha.assert_awaited_once_with(MANANA)


async def test_un_segundo_corte_de_la_misma_fecha_no_se_registra(calendario_repo_mock):
    # Arrange
    calendario_repo_mock.corte_registrado.return_value = True
    uc = _uc(calendario_repo_mock, datetime(2026, 1, 5, 20, 0, tzinfo=LA_PAZ))

    # Act
    confirmado = await uc.ejecutar()

    # Assert
    assert confirmado is False
    calendario_repo_mock.corte_registrado.assert_awaited_once_with(MANANA)
    calendario_repo_mock.registrar_corte.assert_not_awaited()


def test_el_corte_excluye_dias_sin_entrega_y_calendarios_no_activos(construir_calendario):
    # Arrange
    con_dia_sin_entrega = construir_calendario()
    con_dia_sin_entrega.marcar_dia_sin_entrega(MANANA, date(2026, 1, 1))
    cancelado = construir_calendario(estado=EstadoCalendario.CANCELADO)
    descartado = construir_calendario()
    descartado.descartar()
    vigente = construir_calendario()

    # Act
    corte = EntregasDelDiaConfirmadas.armar(
        MANANA, [con_dia_sin_entrega, cancelado, descartado, vigente], datetime(2026, 1, 5, 18, tzinfo=LA_PAZ)
    )

    # Assert
    assert [e.calendario_id for e in corte.entregas] == [vigente.id]


def test_el_corte_incluye_la_entrega_de_manana_de_un_calendario_cancelado_hoy(
    construir_calendario,
):
    # Arrange — R-5: la cancelación respeta los 2 días, así que mañana se entrega igual
    cancelado_hoy = construir_calendario()
    cancelado_hoy.cancelar_calendario(MANANA - timedelta(days=1))

    # Act
    corte = EntregasDelDiaConfirmadas.armar(MANANA, [cancelado_hoy], datetime(2026, 1, 5, 18, tzinfo=LA_PAZ))

    # Assert
    assert [e.calendario_id for e in corte.entregas] == [cancelado_hoy.id]


def test_el_corte_excluye_un_calendario_completado(construir_calendario):
    # Arrange — completar no toca las entregas: siguen PROGRAMADA, pero ya no se preparan
    completado = construir_calendario(estado=EstadoCalendario.COMPLETADO)

    # Act
    corte = EntregasDelDiaConfirmadas.armar(MANANA, [completado], datetime(2026, 1, 5, 18, tzinfo=LA_PAZ))

    # Assert
    assert corte.entregas == ()


def test_el_corte_usa_la_direccion_vigente_del_dia(construir_calendario, direccion_trabajo):
    # Arrange
    calendario = construir_calendario()
    calendario.cambiar_direccion_entrega(MANANA, direccion_trabajo, date(2026, 1, 1))

    # Act
    corte = EntregasDelDiaConfirmadas.armar(MANANA, [calendario], datetime(2026, 1, 5, 18, tzinfo=LA_PAZ))

    # Assert
    assert corte.entregas[0].direccion_entrega == direccion_trabajo


def test_el_corte_lleva_el_contrato_del_calendario(direccion_domicilio):
    # Arrange
    from catering.domain.model import CalendarioEntrega

    contrato_id = uuid4()
    calendario = CalendarioEntrega.crear_para_contrato(
        contrato_id=contrato_id,
        paciente_id=uuid4(),
        fecha_inicio=date(2026, 1, 1),
        duracion_dias=15,
        direccion_default=direccion_domicilio,
    )

    # Act
    corte = EntregasDelDiaConfirmadas.armar(MANANA, [calendario], datetime(2026, 1, 5, 18, tzinfo=LA_PAZ))

    # Assert
    assert corte.entregas[0].contrato_id == contrato_id


class RelojQueCruzaLaMedianoche(Reloj):
    """Cada lectura avanza un minuto: la primera es 23:59 y la segunda ya es el día siguiente."""

    def __init__(self) -> None:
        self._lecturas = iter([
            datetime(2026, 1, 5, 23, 59, tzinfo=LA_PAZ),
            datetime(2026, 1, 6, 0, 0, tzinfo=LA_PAZ),
        ])

    def ahora(self) -> datetime:
        return next(self._lecturas)


async def test_el_corte_lee_el_reloj_una_sola_vez_aunque_cruce_la_medianoche(calendario_repo_mock):
    # Arrange
    calendario_repo_mock.corte_registrado.return_value = False
    calendario_repo_mock.listar_con_entregas_en_fecha.return_value = []
    uc = ConfirmarEntregasDelDiaUseCase(calendario_repo_mock, RelojQueCruzaLaMedianoche(), HORA_CORTE)

    # Act
    await uc.ejecutar()

    # Assert — 23:59 del día 5: se confirma el 6, nunca el 7.
    calendario_repo_mock.corte_registrado.assert_awaited_once_with(MANANA)


async def test_antes_de_la_hora_de_corte_sin_el_corte_de_hoy_lo_recupera(
    calendario_repo_mock, construir_calendario
):
    # Arrange (el servicio estuvo caído desde la hora de corte hasta medianoche)
    calendario = construir_calendario()
    calendario_repo_mock.corte_registrado.return_value = False
    calendario_repo_mock.listar_con_entregas_en_fecha.return_value = [calendario]
    hoy = date(2026, 1, 5)
    ahora = datetime(2026, 1, 5, 0, 5, tzinfo=LA_PAZ)
    uc = _uc(calendario_repo_mock, ahora)

    # Act
    confirmado = await uc.ejecutar()

    # Assert
    assert confirmado is True
    calendario_repo_mock.corte_registrado.assert_awaited_once_with(hoy)
    calendario_repo_mock.listar_con_entregas_en_fecha.assert_awaited_once_with(hoy)
    [corte] = calendario_repo_mock.registrar_corte.await_args.args
    assert corte.fecha_entrega == hoy
    assert [e.numero_dia for e in corte.entregas] == [5]


async def test_despues_de_la_hora_de_corte_no_recupera_el_corte_de_hoy(
    calendario_repo_mock, construir_calendario
):
    # Arrange: después del corte solo cuenta mañana
    calendario_repo_mock.corte_registrado.return_value = False
    calendario_repo_mock.listar_con_entregas_en_fecha.return_value = []
    uc = _uc(calendario_repo_mock, datetime(2026, 1, 5, 18, 30, tzinfo=LA_PAZ))

    # Act
    await uc.ejecutar()

    # Assert
    calendario_repo_mock.corte_registrado.assert_awaited_once_with(MANANA)
