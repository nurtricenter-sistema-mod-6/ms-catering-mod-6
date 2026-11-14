"""T17 (S17) y S22: reglas de creación del calendario, día de reposición y descarte por la saga.

- I-C1 (RN-01b): el calendario cubre 15 o 30 días.
- I-C2: la fecha de fin no es anterior a la de inicio.
- I-C3: un paciente no tiene dos calendarios activos a la vez (calendario solapado).
- Agregar un día de reposición emite `DiaReposicionAgregado`.
- `contrato.anulado` descarta el calendario (estado DESCARTADO), de forma idempotente.
"""
from datetime import date
from uuid import UUID, uuid4

import pytest

from catering.domain.exceptions import (
    CalendarioInactivoError,
    CalendarioSolapadoError,
    DuracionInvalidaError,
    FechaFueraDelRangoAdmitidoError,
    FechasInvalidasError,
    IdInvalidoError,
)
from catering.domain.model import CalendarioEntrega, EstadoCalendario, EstadoEntrega
from catering.domain.model.eventos import (
    CalendarioEntregaCreado,
    DiaReposicionAgregado,
)

INICIO = date(2026, 1, 1)


def _crear(direccion, fecha_fin, **kwargs) -> CalendarioEntrega:
    return CalendarioEntrega.crear(
        paciente_id=uuid4(),
        fecha_inicio=INICIO,
        fecha_fin=fecha_fin,
        direccion_default=direccion,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# I-C1 / I-C2: duración y orden de las fechas
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fecha_fin", [date(2026, 1, 1), date(2026, 1, 14), date(2026, 1, 16), date(2026, 2, 1)])
def test_crear_con_duracion_distinta_de_15_o_30_dias_lanza_duracion_invalida(
    direccion_domicilio, fecha_fin
):
    # Act / Assert
    with pytest.raises(DuracionInvalidaError):
        _crear(direccion_domicilio, fecha_fin)


def test_crear_con_30_dias_genera_30_entregas(direccion_domicilio):
    # Act
    calendario = _crear(direccion_domicilio, date(2026, 1, 30))

    # Assert
    assert calendario.total_dias == 30


def test_crear_con_fin_anterior_al_inicio_lanza_fechas_invalidas(direccion_domicilio):
    # Act / Assert
    with pytest.raises(FechasInvalidasError):
        _crear(direccion_domicilio, date(2025, 12, 31))


def test_crear_para_contrato_calcula_el_fin_y_guarda_el_contrato(direccion_domicilio):
    # Arrange
    contrato_id = uuid4()

    # Act
    calendario = CalendarioEntrega.crear_para_contrato(
        contrato_id=contrato_id,
        paciente_id=uuid4(),
        fecha_inicio=INICIO,
        duracion_dias=15,
        direccion_default=direccion_domicilio,
    )

    # Assert
    assert calendario.contrato_id == contrato_id
    assert calendario.fecha_fin == date(2026, 1, 15)
    assert [type(e) for e in calendario.eventos] == [CalendarioEntregaCreado]


@pytest.mark.parametrize("duracion", [0, -3, 1, 20, 31])
def test_crear_para_contrato_con_duracion_invalida_lanza_duracion_invalida(
    direccion_domicilio, duracion
):
    # Act / Assert
    with pytest.raises(DuracionInvalidaError):
        CalendarioEntrega.crear_para_contrato(
            contrato_id=uuid4(),
            paciente_id=uuid4(),
            fecha_inicio=INICIO,
            duracion_dias=duracion,
            direccion_default=direccion_domicilio,
        )


# ---------------------------------------------------------------------------
# I-C3: calendario solapado
# ---------------------------------------------------------------------------

def test_crear_con_un_calendario_activo_del_paciente_lanza_calendario_solapado(
    construir_calendario, direccion_domicilio
):
    # Arrange
    activo = construir_calendario()

    # Act / Assert
    with pytest.raises(CalendarioSolapadoError):
        CalendarioEntrega.crear(
            paciente_id=activo.paciente_id,
            fecha_inicio=date(2026, 1, 10),
            fecha_fin=date(2026, 1, 24),
            direccion_default=direccion_domicilio,
            calendario_activo_del_paciente=activo,
        )


def test_crear_con_un_calendario_terminado_del_paciente_lo_permite(
    construir_calendario, direccion_domicilio
):
    # Arrange
    terminado = construir_calendario(estado=EstadoCalendario.COMPLETADO)

    # Act
    calendario = CalendarioEntrega.crear(
        paciente_id=terminado.paciente_id,
        fecha_inicio=date(2026, 2, 1),
        fecha_fin=date(2026, 2, 15),
        direccion_default=direccion_domicilio,
        calendario_activo_del_paciente=terminado,
    )

    # Assert
    assert calendario.estado is EstadoCalendario.ACTIVO


# ---------------------------------------------------------------------------
# Día de reposición
# ---------------------------------------------------------------------------

def test_agregar_dia_reposicion_emite_dia_reposicion_agregado(construir_calendario):
    # Arrange
    calendario = construir_calendario()
    calendario.extraer_eventos()

    # Act
    reposicion = calendario.agregar_dia_reposicion(motivo="PAQUETE_DANADO")

    # Assert
    assert calendario.eventos == [
        DiaReposicionAgregado(
            calendario_id=calendario.id,
            entrega_id=reposicion.id,
            fecha_entrega=date(2026, 1, 16),
            motivo="PAQUETE_DANADO",
            ocurrido_en=calendario.eventos[0].ocurrido_en,
        )
    ]


# ---------------------------------------------------------------------------
# Descarte por contrato.anulado (S22)
# ---------------------------------------------------------------------------

def test_descartar_deja_el_calendario_descartado_y_cancela_las_entregas_programadas(
    construir_calendario,
):
    # Arrange
    calendario = construir_calendario()
    calendario.extraer_eventos()

    # Act
    calendario.descartar()

    # Assert
    assert calendario.estado is EstadoCalendario.DESCARTADO
    assert all(e.estado is EstadoEntrega.CANCELADA for e in calendario.entregas)
    assert calendario.eventos == []


def test_descartar_dos_veces_no_falla_ni_cambia_nada(construir_calendario):
    # Arrange
    calendario = construir_calendario()
    calendario.descartar()

    # Act
    calendario.descartar()

    # Assert
    assert calendario.estado is EstadoCalendario.DESCARTADO


def test_descartar_un_calendario_completado_lanza_calendario_inactivo(construir_calendario):
    # Arrange
    calendario = construir_calendario(estado=EstadoCalendario.COMPLETADO)

    # Act / Assert
    with pytest.raises(CalendarioInactivoError):
        calendario.descartar()


# ---------------------------------------------------------------------------
# Rango de fechas del dominio (decisión A, L28): nunca desborda `timedelta`
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("inicio", "fin"),
    [
        (date(9999, 12, 17), date(9999, 12, 31)),
        (date(2099, 12, 20), date(2100, 1, 3)),
        (date(1999, 12, 20), date(2000, 1, 3)),
    ],
)
def test_crear_con_fechas_fuera_del_rango_del_dominio_lanza_fecha_fuera_del_rango_admitido(
    direccion_domicilio, inicio, fin
):
    # Act / Assert — un código por caso: no es el mismo error que fin < inicio
    with pytest.raises(FechaFueraDelRangoAdmitidoError):
        CalendarioEntrega.crear(
            paciente_id=uuid4(), fecha_inicio=inicio, fecha_fin=fin, direccion_default=direccion_domicilio
        )


@pytest.mark.parametrize("inicio", [date(9999, 12, 31), date(9999, 12, 20), date(1999, 12, 31)])
def test_crear_para_contrato_con_inicio_fuera_del_rango_lanza_fecha_fuera_del_rango_admitido(
    direccion_domicilio, inicio
):
    # Act / Assert
    with pytest.raises(FechaFueraDelRangoAdmitidoError):
        CalendarioEntrega.crear_para_contrato(
            contrato_id=uuid4(),
            paciente_id=uuid4(),
            fecha_inicio=inicio,
            duracion_dias=15,
            direccion_default=direccion_domicilio,
        )


def test_crear_con_paciente_vacio_lanza_id_invalido(direccion_domicilio):
    # Act / Assert — D6: el UUID nulo no es un paciente; root: id vacío ⇒ ID_INVALIDO
    with pytest.raises(IdInvalidoError) as error:
        CalendarioEntrega.crear(
            paciente_id=UUID(int=0),
            fecha_inicio=INICIO,
            fecha_fin=date(2026, 1, 15),
            direccion_default=direccion_domicilio,
        )

    assert error.value.codigo == "ID_INVALIDO"
    assert str(error.value) == "El identificador 'pacienteId' no tiene un formato válido."


def test_crear_con_plan_nutricional_vacio_lanza_id_invalido(direccion_domicilio):
    # Act / Assert
    with pytest.raises(IdInvalidoError) as error:
        _crear(direccion_domicilio, date(2026, 1, 15), plan_nutricional_id=UUID(int=0))

    assert str(error.value) == "El identificador 'planNutricionalId' no tiene un formato válido."


def test_crear_en_los_bordes_del_rango_del_dominio_lo_permite(direccion_domicilio):
    # Act
    primero = CalendarioEntrega.crear(
        paciente_id=uuid4(),
        fecha_inicio=date(2000, 1, 1),
        fecha_fin=date(2000, 1, 15),
        direccion_default=direccion_domicilio,
    )
    ultimo = CalendarioEntrega.crear(
        paciente_id=uuid4(),
        fecha_inicio=date(2099, 12, 17),
        fecha_fin=date(2099, 12, 31),
        direccion_default=direccion_domicilio,
    )

    # Assert
    assert primero.total_dias == 15
    assert ultimo.total_dias == 15
