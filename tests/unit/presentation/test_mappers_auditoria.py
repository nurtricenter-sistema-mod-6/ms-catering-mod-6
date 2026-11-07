"""S23: las respuestas devuelven fecha_creacion y fecha_modificacion en UTC-4 (America/La_Paz)."""
from datetime import date, datetime, timezone
from uuid import uuid4

from catering.domain.model import CalendarioEntrega, DireccionEntrega, EstadoCalendario
from catering.domain.model.direccion_habitual import DireccionHabitual
from catering.domain.model.entrega import Entrega
from catering.domain.model.enums import EstadoEntrega
from catering.presentation.api.schemas import calendario_to_response
from catering.presentation.api.schemas.mappers import (
    direccion_habitual_to_response,
    entrega_to_response,
)

# 13:30 UTC = 09:30 en La Paz.
CREADO_UTC = datetime(2026, 3, 1, 13, 30, tzinfo=timezone.utc)
MODIFICADO_UTC = datetime(2026, 3, 2, 3, 15, tzinfo=timezone.utc)


def _calendario() -> CalendarioEntrega:
    calendario_id = uuid4()
    entrega = Entrega(
        id=uuid4(),
        calendario_id=calendario_id,
        fecha=date(2026, 3, 5),
        estado=EstadoEntrega.PROGRAMADA,
        direccion=DireccionEntrega(direccion="Av. Banzer 123"),
        fecha_creacion=CREADO_UTC,
        fecha_modificacion=MODIFICADO_UTC,
    )
    habitual = DireccionHabitual(
        id=uuid4(),
        calendario_id=calendario_id,
        paciente_id=uuid4(),
        nombre="Casa",
        direccion=DireccionEntrega(direccion="Av. Banzer 123"),
        fecha_creacion=CREADO_UTC,
        fecha_modificacion=CREADO_UTC,
    )
    return CalendarioEntrega(
        id=calendario_id,
        paciente_id=uuid4(),
        fecha_inicio=date(2026, 3, 1),
        fecha_fin=date(2026, 3, 15),
        estado=EstadoCalendario.ACTIVO,
        entregas=[entrega],
        direcciones_habituales=[habitual],
        dias_sin_entrega=[],
        contrato_id=uuid4(),
        fecha_creacion=CREADO_UTC,
        fecha_modificacion=MODIFICADO_UTC,
    )


def test_calendario_se_devuelve_con_sus_fechas_de_auditoria_en_menos_cuatro():
    # Arrange
    calendario = _calendario()

    # Act
    cuerpo = calendario_to_response(calendario).model_dump(mode="json")

    # Assert
    assert cuerpo["fecha_creacion"] == "2026-03-01T09:30:00-04:00"
    assert cuerpo["fecha_modificacion"] == "2026-03-01T23:15:00-04:00"
    assert cuerpo["contrato_id"] == str(calendario.contrato_id)


def test_entrega_y_direccion_habitual_se_devuelven_con_sus_fechas_de_auditoria():
    # Arrange
    calendario = _calendario()

    # Act
    entrega = entrega_to_response(calendario.entregas[0]).model_dump(mode="json")
    habitual = direccion_habitual_to_response(calendario.direcciones_habituales[0]).model_dump(mode="json")

    # Assert
    assert entrega["fecha_creacion"] == "2026-03-01T09:30:00-04:00"
    assert entrega["fecha_modificacion"] == "2026-03-01T23:15:00-04:00"
    assert habitual["fecha_creacion"] == "2026-03-01T09:30:00-04:00"


def test_un_calendario_aun_no_persistido_devuelve_las_fechas_en_null(construir_calendario):
    # Arrange
    calendario = construir_calendario()

    # Act
    cuerpo = calendario_to_response(calendario).model_dump(mode="json")

    # Assert
    assert cuerpo["fecha_creacion"] is None
    assert cuerpo["entregas"][0]["fecha_modificacion"] is None
