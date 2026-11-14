"""Pruebas del middleware `LimitesDeSolicitud` (413 y 415, S27 / D2.1).

Es ASGI puro: se invoca con un `scope`, un `receive` y un `send` hechos a mano, sin
cliente HTTP ni base de datos. Que la app real lo tenga instalado lo cubre
`tests/integration/test_errores_y_seguridad.py`.
"""
import json

import pytest
from starlette.exceptions import HTTPException

from catering.presentation.api.limites import LimitesDeSolicitud

MAX_BYTES = 10


class _AppQueLeeElCuerpo:
    """App ASGI mínima: lee todo el cuerpo y anota que fue llamada."""

    def __init__(self) -> None:
        self.llamada = False
        self.cuerpo = b""

    async def __call__(self, scope, receive, send) -> None:
        self.llamada = True
        while True:
            mensaje = await receive()
            self.cuerpo += mensaje.get("body", b"")
            if not mensaje.get("more_body"):
                break


def _scope(cabeceras: dict[str, str], tipo: str = "http") -> dict:
    return {
        "type": tipo,
        "method": "POST",
        "path": "/calendarios",
        "headers": [(k.lower().encode(), v.encode()) for k, v in cabeceras.items()],
    }


def _receive(*partes: bytes):
    mensajes = [
        {"type": "http.request", "body": parte, "more_body": i < len(partes) - 1}
        for i, parte in enumerate(partes)
    ]

    async def receive():
        return mensajes.pop(0)

    return receive


async def _ejecutar(cabeceras: dict[str, str], *partes: bytes):
    app = _AppQueLeeElCuerpo()
    enviados: list[dict] = []

    async def send(mensaje):
        enviados.append(mensaje)

    await LimitesDeSolicitud(app, max_bytes=MAX_BYTES)(_scope(cabeceras), _receive(*partes), send)
    return app, enviados


def _status_y_cuerpo(enviados: list[dict]) -> tuple[int, dict]:
    inicio = next(m for m in enviados if m["type"] == "http.response.start")
    cuerpo = b"".join(m.get("body", b"") for m in enviados if m["type"] == "http.response.body")
    return inicio["status"], json.loads(cuerpo)


async def test_un_content_length_mayor_que_el_maximo_responde_413_sin_llamar_a_la_app():
    # Act
    app, enviados = await _ejecutar(
        {"Content-Type": "application/json", "Content-Length": str(MAX_BYTES + 1)}, b"x" * 11
    )

    # Assert
    assert not app.llamada
    assert _status_y_cuerpo(enviados) == (
        413,
        {"codigo": "SOLICITUD_DEMASIADO_GRANDE", "mensaje": "La solicitud supera el tamaño máximo permitido."},
    )


@pytest.mark.parametrize("tipo", ["text/plain", "application/xml", None])
async def test_un_cuerpo_que_no_es_json_responde_415_sin_llamar_a_la_app(tipo):
    # Arrange
    cabeceras = {"Content-Length": "4"}
    if tipo:
        cabeceras["Content-Type"] = tipo

    # Act
    app, enviados = await _ejecutar(cabeceras, b"hola")

    # Assert
    assert not app.llamada
    assert _status_y_cuerpo(enviados) == (
        415,
        {"codigo": "TIPO_DE_CONTENIDO_NO_SOPORTADO",
         "mensaje": "El tipo de contenido de la solicitud no está soportado."},
    )


@pytest.mark.parametrize("tipo", ["application/json", "application/json; charset=utf-8", "application/merge-patch+json"])
async def test_un_cuerpo_json_dentro_del_maximo_llega_entero_a_la_app(tipo):
    # Act
    app, enviados = await _ejecutar({"Content-Type": tipo, "Content-Length": "2"}, b"{}")

    # Assert
    assert app.llamada
    assert app.cuerpo == b"{}"
    assert enviados == []


async def test_una_peticion_sin_cuerpo_no_exige_tipo_de_contenido():
    # Act — p. ej. un GET o un DELETE
    app, _ = await _ejecutar({}, b"")

    # Assert
    assert app.llamada


async def test_un_cuerpo_por_partes_que_supera_el_maximo_corta_con_413_al_leerlo():
    # Act / Assert — sin Content-Length el límite se aplica a lo que la app va leyendo
    with pytest.raises(HTTPException) as error:
        await _ejecutar(
            {"Content-Type": "application/json", "Transfer-Encoding": "chunked"}, b"x" * 6, b"x" * 6
        )

    assert error.value.status_code == 413


async def test_un_scope_que_no_es_http_pasa_sin_revisarse():
    # Arrange
    app = _AppQueLeeElCuerpo()

    async def send(_):
        raise AssertionError("no debe responder")

    # Act
    await LimitesDeSolicitud(app, max_bytes=MAX_BYTES)(_scope({}, tipo="lifespan"), _receive(b""), send)

    # Assert
    assert app.llamada
