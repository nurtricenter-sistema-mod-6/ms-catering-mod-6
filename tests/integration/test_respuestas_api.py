"""A5 (S27): toda escritura responde 200 con el recurso tal como lo devuelve su GET.

Ni 201 ni 204: el cliente no necesita una segunda petición para ver el efecto de la
primera. Cada test compara el cuerpo de la escritura con el `GET /calendarios/{id}`
que la sigue: si difieren, la escritura devolvió un estado distinto del guardado.
"""
from uuid import uuid4

import pytest

from tests.integration.test_calendarios_api_flujo_correcto import (
    DIRECCION_TRABAJO,
    cuerpo_calendario,
    entrega_del,
)

pytestmark = pytest.mark.integration


async def _crear(cliente) -> dict:
    respuesta = await cliente.post("/calendarios", json=cuerpo_calendario(str(uuid4())))
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


async def _assert_igual_a_su_get(cliente, respuesta, calendario_id: str) -> dict:
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == (await cliente.get(f"/calendarios/{calendario_id}")).json()
    return respuesta.json()


async def test_crear_calendario_responde_200_con_el_calendario_de_su_get(cliente):
    # Act
    respuesta = await cliente.post("/calendarios", json=cuerpo_calendario(str(uuid4())))

    # Assert
    await _assert_igual_a_su_get(cliente, respuesta, respuesta.json()["id"])


async def test_cambiar_la_direccion_de_un_dia_responde_el_calendario_actualizado(cliente):
    # Arrange
    calendario_id = (await _crear(cliente))["id"]

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-01-05/direccion",
        json={"nuevaDireccion": DIRECCION_TRABAJO},
    )

    # Assert
    cuerpo = await _assert_igual_a_su_get(cliente, respuesta, calendario_id)
    assert entrega_del(cuerpo, "2099-01-05")["direccion"] == DIRECCION_TRABAJO["direccion"]


async def test_marcar_un_dia_sin_entrega_responde_el_calendario_actualizado(cliente):
    # Arrange
    calendario_id = (await _crear(cliente))["id"]

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-01-05/sin-entrega", json={"motivo": "viaje"}
    )

    # Assert
    cuerpo = await _assert_igual_a_su_get(cliente, respuesta, calendario_id)
    assert entrega_del(cuerpo, "2099-01-05")["estado"] == "SIN_ENTREGA"


async def test_registrar_y_asignar_una_direccion_habitual_responden_el_calendario(cliente):
    # Arrange
    calendario_id = (await _crear(cliente))["id"]

    # Act
    registro = await cliente.post(
        f"/calendarios/{calendario_id}/direcciones",
        json={"nombre": "trabajo", "direccion": DIRECCION_TRABAJO},
    )
    registrado = await _assert_igual_a_su_get(cliente, registro, calendario_id)
    asignacion = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-01-06/direccion-habitual",
        json={"nombreDireccion": "trabajo"},
    )

    # Assert
    asignado = await _assert_igual_a_su_get(cliente, asignacion, calendario_id)
    assert [d["nombre"] for d in registrado["direccionesHabituales"]] == ["trabajo"]
    assert entrega_del(asignado, "2099-01-06")["direccion"] == DIRECCION_TRABAJO["direccion"]


async def test_cancelar_un_calendario_responde_el_calendario_cancelado(cliente):
    # Arrange — la cancelación es lógica: el recurso sigue existiendo
    calendario_id = (await _crear(cliente))["id"]

    # Act
    respuesta = await cliente.delete(f"/calendarios/{calendario_id}")

    # Assert
    cuerpo = await _assert_igual_a_su_get(cliente, respuesta, calendario_id)
    assert cuerpo["estado"] == "CANCELADO"


# ---------------------------------------------------------------------------
# A5 (S27): los nombres JSON en HTTP son camelCase; los eventos siguen M7
# ---------------------------------------------------------------------------

def _claves(valor) -> set[str]:
    if isinstance(valor, dict):
        return set(valor) | {c for v in valor.values() for c in _claves(v)}
    if isinstance(valor, list):
        return {c for v in valor for c in _claves(v)}
    return set()


async def test_el_calendario_se_devuelve_con_nombres_en_camel_case(cliente):
    # Arrange
    calendario_id = (await _crear(cliente))["id"]
    await cliente.post(
        f"/calendarios/{calendario_id}/direcciones",
        json={"nombre": "trabajo", "direccion": DIRECCION_TRABAJO},
    )

    # Act
    cuerpo = (await cliente.get(f"/calendarios/{calendario_id}")).json()

    # Assert
    assert not [clave for clave in _claves(cuerpo) if "_" in clave]
    assert {"pacienteId", "totalDias", "direccionesHabituales", "fechaCreacion"} <= set(cuerpo)
    assert {"tieneEtiqueta", "direccionPendiente"} <= set(cuerpo["entregas"][0])
    assert "esPrincipal" in cuerpo["direccionesHabituales"][0]


async def test_un_cuerpo_con_nombres_en_snake_case_ya_no_se_acepta(cliente):
    # Arrange
    cuerpo = {
        "paciente_id": str(uuid4()),
        "fecha_inicio": "2099-01-01",
        "fecha_fin": "2099-01-15",
        "direccion_inicial": DIRECCION_TRABAJO,
    }

    # Act
    respuesta = await cliente.post("/calendarios", json=cuerpo)

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json() == {
        "codigo": "SOLICITUD_INVALIDA",
        "mensaje": "El campo 'pacienteId' no tiene un valor válido.",
    }
