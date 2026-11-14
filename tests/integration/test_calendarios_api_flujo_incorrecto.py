"""Pruebas de integración del agregado CalendarioEntrega — flujos incorrectos.

Las pruebas unitarias ya comprueban que el dominio lanza la excepción correcta.
Lo que aquí se verifica es lo que ninguna de ellas puede ver:

1. Que el pipeline de `presentation/api/errores.py` traduce cada excepción de
   dominio al **status HTTP y al cuerpo `{codigo, mensaje}`** (S19): 400 las reglas
   de negocio, la validación de entrada y el recurso inexistente (nunca 422 ni 404), 409.
2. Que tras un error **no queda nada escrito** en la base — es decir, que el
   `rollback` de `get_db_session` funciona de verdad. Es el equivalente
   integrado del `calendario_repo_mock.guardar.assert_not_awaited()` de las
   unitarias.

La última sección cubre los antiguos **hallazgos** (peticiones que terminaban en
500): desde S19 todos responden un 4xx con su `codigo`.
"""

from uuid import uuid4

import pytest

from tests.integration.test_calendarios_api_flujo_correcto import (
    DIRECCION_TRABAJO,
    cuerpo_calendario,
    entrega_del,
)

pytestmark = pytest.mark.integration


async def _crear_calendario(cliente, **cambios) -> str:
    """Crea un calendario válido (2099, 15 días) y devuelve su id."""
    respuesta = await cliente.post("/calendarios", json=cuerpo_calendario(str(uuid4()), **cambios))
    assert respuesta.status_code == 201
    return respuesta.json()["id"]


# ---------------------------------------------------------------------------
# 400 — recursos que no existen (D2: el 404 queda solo para un path inexistente)
# ---------------------------------------------------------------------------

async def test_obtener_calendario_inexistente_devuelve_400(cliente):
    # Act
    respuesta = await cliente.get(f"/calendarios/{uuid4()}")

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "CALENDARIO_NO_ENCONTRADO"
    assert set(respuesta.json()) == {"codigo", "mensaje"}


async def test_obtener_calendario_de_un_paciente_sin_calendario_devuelve_400(cliente):
    # Act
    respuesta = await cliente.get(f"/calendarios/paciente/{uuid4()}")

    # Assert — un código por caso: no es lo mismo que un id de calendario que no existe
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "PACIENTE_SIN_CALENDARIO_ACTIVO"
    assert "paciente" in respuesta.json()["mensaje"].lower()


async def test_listar_entregas_de_un_calendario_inexistente_devuelve_400(cliente):
    # Act
    respuesta = await cliente.get(f"/calendarios/{uuid4()}/entregas")

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "CALENDARIO_NO_ENCONTRADO"


async def test_cambiar_direccion_en_calendario_inexistente_devuelve_400(cliente):
    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{uuid4()}/entregas/2099-01-05/direccion",
        json={"nueva_direccion": DIRECCION_TRABAJO},
    )

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "CALENDARIO_NO_ENCONTRADO"


async def test_cancelar_calendario_inexistente_devuelve_400(cliente):
    # Act
    respuesta = await cliente.delete(f"/calendarios/{uuid4()}")

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "CALENDARIO_NO_ENCONTRADO"


# ---------------------------------------------------------------------------
# 409 — conflictos con el estado actual del agregado
# ---------------------------------------------------------------------------

async def test_marcar_dos_veces_sin_entrega_el_mismo_dia_devuelve_409(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)
    await cliente.patch(f"/calendarios/{calendario_id}/entregas/2099-01-05/sin-entrega", json={})

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-01-05/sin-entrega", json={"motivo": "Otra vez"}
    )

    # Assert
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "ENTREGA_NO_MODIFICABLE"

    # El primer marcado sigue ahí: el rollback del segundo no lo deshizo.
    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2099-01-05")["estado"] == "SIN_ENTREGA"


async def test_cambiar_direccion_de_un_dia_sin_entrega_devuelve_409_y_no_la_cambia(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)
    await cliente.patch(f"/calendarios/{calendario_id}/entregas/2099-01-05/sin-entrega", json={})

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-01-05/direccion",
        json={"nueva_direccion": DIRECCION_TRABAJO},
    )

    # Assert
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "ENTREGA_NO_MODIFICABLE"

    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2099-01-05")["direccion"] == "Av. Banzer 123"


async def test_modificar_un_calendario_cancelado_devuelve_409_y_no_lo_altera(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)
    await cliente.delete(f"/calendarios/{calendario_id}")

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-01-05/direccion",
        json={"nueva_direccion": DIRECCION_TRABAJO},
    )

    # Assert
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "CALENDARIO_INACTIVO"

    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2099-01-05")["direccion"] == "Av. Banzer 123"
    assert entrega_del(calendario, "2099-01-05")["estado"] == "CANCELADA"


async def test_cancelar_dos_veces_un_calendario_devuelve_409(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)
    await cliente.delete(f"/calendarios/{calendario_id}")

    # Act
    respuesta = await cliente.delete(f"/calendarios/{calendario_id}")

    # Assert
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "CALENDARIO_INACTIVO"


async def test_registrar_una_direccion_habitual_duplicada_devuelve_409_y_no_la_duplica(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)
    cuerpo = {"nombre": "trabajo", "direccion": DIRECCION_TRABAJO}
    await cliente.post(f"/calendarios/{calendario_id}/direcciones", json=cuerpo)

    # Act
    respuesta = await cliente.post(f"/calendarios/{calendario_id}/direcciones", json=cuerpo)

    # Assert
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "DIRECCION_HABITUAL_DUPLICADA"

    direcciones = (await cliente.get(f"/calendarios/{calendario_id}/direcciones")).json()
    assert len(direcciones) == 1


# ---------------------------------------------------------------------------
# 400 — datos que violan una regla de negocio o el contrato de la API (nunca 422)
# ---------------------------------------------------------------------------

async def test_cambiar_direccion_sin_dos_dias_de_anticipacion_devuelve_400(cliente):
    """HU-28. El calendario está en 2020: cualquier "hoy" es posterior a la entrega."""
    # Arrange
    calendario_id = await _crear_calendario(cliente, fecha_inicio="2020-01-01", fecha_fin="2020-01-15")

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2020-01-05/direccion",
        json={"nueva_direccion": DIRECCION_TRABAJO},
    )

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "ANTICIPACION_INSUFICIENTE"

    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2020-01-05")["direccion"] == "Av. Banzer 123"


async def test_marcar_sin_entrega_sin_dos_dias_de_anticipacion_devuelve_400(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente, fecha_inicio="2020-01-01", fecha_fin="2020-01-15")

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2020-01-05/sin-entrega", json={}
    )

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "ANTICIPACION_INSUFICIENTE"

    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2020-01-05")["estado"] == "PROGRAMADA"


async def test_cambiar_direccion_de_una_fecha_fuera_del_calendario_devuelve_400(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)

    # Act — el calendario termina el 2099-01-15
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-02-01/direccion",
        json={"nueva_direccion": DIRECCION_TRABAJO},
    )

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "FECHA_FUERA_DE_RANGO"


async def test_crear_calendario_sin_paciente_id_devuelve_400_solicitud_invalida(cliente):
    """Este 400 no lo produce el dominio, sino la validación de Pydantic."""
    # Arrange
    cuerpo = cuerpo_calendario(str(uuid4()))
    del cuerpo["paciente_id"]

    # Act
    respuesta = await cliente.post("/calendarios", json=cuerpo)

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "SOLICITUD_INVALIDA"
    assert "pacienteId" in respuesta.json()["mensaje"]


async def test_usar_una_fecha_mal_formada_en_la_ruta_devuelve_400_solicitud_invalida(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/no-es-fecha/sin-entrega", json={}
    )

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "SOLICITUD_INVALIDA"
    assert "fecha" in respuesta.json()["mensaje"]


async def test_pedir_un_calendario_con_un_id_que_no_es_uuid_devuelve_400(cliente):
    # Act
    respuesta = await cliente.get("/calendarios/123")

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "ID_INVALIDO"


# ---------------------------------------------------------------------------
# Creación del calendario (I-C1, I-C2, I-C3)
# ---------------------------------------------------------------------------

async def test_crear_calendario_de_un_solo_dia_devuelve_400_duracion_invalida(cliente):
    """I-C1 (RN-01b): solo se admiten 15 o 30 días."""
    # Arrange
    paciente_id = str(uuid4())
    cuerpo = cuerpo_calendario(paciente_id, fecha_inicio="2099-03-01", fecha_fin="2099-03-01")

    # Act
    respuesta = await cliente.post("/calendarios", json=cuerpo)

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "DURACION_INVALIDA"
    assert (await cliente.get(f"/calendarios/paciente/{paciente_id}")).status_code == 400


async def test_crear_un_segundo_calendario_activo_del_mismo_paciente_devuelve_409(cliente):
    """I-C3: antes, dos calendarios activos rompían `GET /calendarios/paciente/{id}`
    con `MultipleResultsFound` (500)."""
    # Arrange
    paciente_id = str(uuid4())
    primero = await cliente.post("/calendarios", json=cuerpo_calendario(paciente_id))
    assert primero.status_code == 201

    # Act
    segundo = await cliente.post(
        "/calendarios",
        json=cuerpo_calendario(paciente_id, fecha_inicio="2099-02-01", fecha_fin="2099-02-15"),
    )

    # Assert
    assert segundo.status_code == 409
    assert segundo.json()["codigo"] == "CALENDARIO_SOLAPADO"
    consulta = await cliente.get(f"/calendarios/paciente/{paciente_id}")
    assert consulta.status_code == 200
    assert consulta.json()["id"] == primero.json()["id"]


# ---------------------------------------------------------------------------
# Antiguos hallazgos: ya no terminan en 500
# ---------------------------------------------------------------------------

async def test_asignar_una_direccion_habitual_inexistente_devuelve_400_y_no_cambia_la_entrega(
    cliente,
):
    # Arrange
    calendario_id = await _crear_calendario(cliente)

    # Act
    respuesta = await cliente.patch(
        f"/calendarios/{calendario_id}/entregas/2099-01-05/direccion-habitual",
        json={"nombre_direccion": "gimnasio"},
    )

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "DIRECCION_HABITUAL_NO_ENCONTRADA"
    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2099-01-05")["direccion"] == "Av. Banzer 123"


async def test_crear_calendario_con_direccion_vacia_devuelve_400_y_no_lo_guarda(cliente):
    """`DireccionEntrega` lanza `ValueError`: el pipeline lo traduce a 400."""
    # Arrange
    paciente_id = str(uuid4())
    cuerpo = {**cuerpo_calendario(paciente_id), "direccion_inicial": {"direccion": "   "}}

    # Act
    respuesta = await cliente.post("/calendarios", json=cuerpo)

    # Assert
    assert respuesta.status_code == 400
    assert respuesta.json()["codigo"] == "VALOR_INVALIDO"
    assert (await cliente.get(f"/calendarios/paciente/{paciente_id}")).status_code == 400
