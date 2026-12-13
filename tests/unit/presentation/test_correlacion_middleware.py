"""Pruebas del middleware `CorrelacionDeSolicitud` (H3).

Es ASGI puro: se invoca con un `scope`, un `receive` y un `send` hechos a mano, sin cliente
HTTP ni base de datos. Que la app real lo tenga instalado lo cubre
`tests/integration/test_correlacion.py`.
"""
import pytest

from catering.infrastructure.correlacion import actual, es_valido
from catering.presentation.api.correlacion import CorrelacionDeSolicitud


class _AppQueResponde:
    """App ASGI mínima: anota el id del contexto y responde 200 sin cuerpo."""

    def __init__(self, falla: bool = False) -> None:
        self.id_visto: str | None = None
        self.falla = falla

    async def __call__(self, scope, receive, send) -> None:
        self.id_visto = actual()
        if self.falla:
            raise RuntimeError("bug")
        await send({"type": "http.response.start", "status": 200, "headers": [(b"x-otra", b"1")]})
        await send({"type": "http.response.body", "body": b""})


def _scope(cabeceras: dict[str, str], tipo: str = "http") -> dict:
    return {
        "type": tipo,
        "method": "GET",
        "path": "/calendarios",
        "headers": [(k.lower().encode(), v.encode()) for k, v in cabeceras.items()],
    }


async def _receive():
    return {"type": "http.request", "body": b""}


async def _ejecutar(cabeceras: dict[str, str], app=None):
    app = app or _AppQueResponde()
    enviados: list[dict] = []

    async def send(mensaje):
        enviados.append(mensaje)

    await CorrelacionDeSolicitud(app)(_scope(cabeceras), _receive, send)
    return app, enviados


def _cabecera_de_respuesta(enviados: list[dict]) -> str:
    inicio = next(m for m in enviados if m["type"] == "http.response.start")
    valores = [v.decode() for k, v in inicio["headers"] if k == b"x-correlation-id"]
    assert len(valores) == 1
    return valores[0]


async def test_un_id_valido_se_devuelve_en_la_respuesta():
    # Act
    _, enviados = await _ejecutar({"X-Correlation-Id": "pedido-123"})

    # Assert
    assert _cabecera_de_respuesta(enviados) == "pedido-123"


async def test_un_id_valido_queda_como_contexto_mientras_corre_la_app():
    # Act
    app, _ = await _ejecutar({"X-Correlation-Id": "pedido-123"})

    # Assert
    assert app.id_visto == "pedido-123"
    assert actual() is None


async def test_sin_id_se_genera_uno_valido_y_es_el_mismo_que_ve_la_app():
    # Act
    app, enviados = await _ejecutar({})

    # Assert
    generado = _cabecera_de_respuesta(enviados)
    assert es_valido(generado)
    assert app.id_visto == generado


@pytest.mark.parametrize("invalido", ["con espacios", "A" * 65])
async def test_un_id_invalido_se_reemplaza_por_uno_nuevo(invalido):
    # Act
    _, enviados = await _ejecutar({"X-Correlation-Id": invalido})

    # Assert
    devuelto = _cabecera_de_respuesta(enviados)
    assert devuelto != invalido
    assert es_valido(devuelto)


async def test_conserva_las_demas_cabeceras_de_la_respuesta():
    # Act
    _, enviados = await _ejecutar({"X-Correlation-Id": "abc"})

    # Assert
    inicio = next(m for m in enviados if m["type"] == "http.response.start")
    assert (b"x-otra", b"1") in inicio["headers"]


async def test_una_excepcion_no_controlada_responde_500_con_la_cabecera_y_se_propaga():
    # Act / Assert
    enviados: list[dict] = []

    async def send(mensaje):
        enviados.append(mensaje)

    with pytest.raises(RuntimeError):
        await CorrelacionDeSolicitud(_AppQueResponde(falla=True))(
            _scope({"X-Correlation-Id": "id-500"}), _receive, send
        )

    inicio = next(m for m in enviados if m["type"] == "http.response.start")
    assert inicio["status"] == 500
    assert _cabecera_de_respuesta(enviados) == "id-500"


async def test_un_scope_que_no_es_http_pasa_sin_tocarse():
    # Arrange
    app = _AppQueResponde()

    async def send(_):
        pass

    # Act
    await CorrelacionDeSolicitud(app)(_scope({}, tipo="lifespan"), _receive, send)

    # Assert
    assert app.id_visto is None
