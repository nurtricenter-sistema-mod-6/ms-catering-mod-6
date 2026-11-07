"""S23 por HTTP: fecha_creacion y fecha_modificacion se devuelven en UTC-4 (-04:00).

Las fija la persistencia con el reloj de la auditoría; aquí se fija ese reloj para que las
fechas sean deterministas. Cambiar la dirección de una entrega (un objeto de valor de una fila
hija) mueve la fecha de modificación de la entrega y del calendario dueño.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from catering.application.reloj import Reloj
from catering.infrastructure.persistence import auditoria
from tests.integration.test_calendarios_api_flujo_correcto import DIRECCION_TRABAJO, cuerpo_calendario

pytestmark = pytest.mark.integration

LA_PAZ = timezone(timedelta(hours=-4))


class RelojFijo(Reloj):
    def __init__(self, ahora: datetime) -> None:
        self.instante = ahora

    def ahora(self) -> datetime:
        return self.instante


@pytest.fixture
def reloj_auditoria():
    reloj = RelojFijo(datetime(2026, 3, 1, 9, 0, tzinfo=LA_PAZ))
    anterior = auditoria.usar_reloj(reloj)
    yield reloj
    auditoria.usar_reloj(anterior)


async def test_crear_calendario_devuelve_las_fechas_de_auditoria_en_menos_cuatro(cliente, reloj_auditoria):
    # Act
    respuesta = await cliente.post("/calendarios", json=cuerpo_calendario(str(uuid4())))

    # Assert
    assert respuesta.status_code == 201
    cuerpo = respuesta.json()
    assert cuerpo["fecha_creacion"] == "2026-03-01T09:00:00-04:00"
    assert cuerpo["fecha_modificacion"] == "2026-03-01T09:00:00-04:00"
    assert cuerpo["entregas"][0]["fecha_creacion"] == "2026-03-01T09:00:00-04:00"
    assert cuerpo["contrato_id"] is None


async def test_cambiar_la_direccion_de_un_dia_mueve_la_modificacion_de_la_entrega_y_del_calendario(
    cliente, reloj_auditoria
):
    # Arrange
    creado = (await cliente.post("/calendarios", json=cuerpo_calendario(str(uuid4())))).json()
    reloj_auditoria.instante = datetime(2026, 3, 2, 18, 45, tzinfo=LA_PAZ)

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{creado['id']}/entregas/2099-01-05/direccion",
        json={"nueva_direccion": DIRECCION_TRABAJO},
    )

    # Assert
    assert respuesta.status_code == 204
    calendario = (await cliente.get(f"/calendarios/{creado['id']}")).json()
    entregas = (await cliente.get(f"/calendarios/{creado['id']}/entregas")).json()
    cambiada = next(e for e in entregas if e["fecha"] == "2099-01-05")
    intacta = next(e for e in entregas if e["fecha"] == "2099-01-06")
    assert calendario["fecha_creacion"] == "2026-03-01T09:00:00-04:00"
    assert calendario["fecha_modificacion"] == "2026-03-02T18:45:00-04:00"
    assert cambiada["fecha_modificacion"] == "2026-03-02T18:45:00-04:00"
    assert intacta["fecha_modificacion"] == "2026-03-01T09:00:00-04:00"


async def test_registrar_una_direccion_habitual_la_devuelve_con_sus_fechas(cliente, reloj_auditoria):
    # Arrange
    creado = (await cliente.post("/calendarios", json=cuerpo_calendario(str(uuid4())))).json()

    # Act
    await cliente.post(
        f"/calendarios/{creado['id']}/direcciones",
        json={"nombre": "Oficina", "direccion": DIRECCION_TRABAJO},
    )

    # Assert
    [habitual] = (await cliente.get(f"/calendarios/{creado['id']}/direcciones")).json()
    assert habitual["fecha_creacion"] == "2026-03-01T09:00:00-04:00"
