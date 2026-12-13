"""Middleware del `X-Correlation-Id` (H3).

Toma la cabecera de la petición si cumple `^[A-Za-z0-9._-]{1,64}$` o genera una nueva (nunca
rechaza), la fija como contexto mientras corre la app y la devuelve en toda respuesta. Se
registra el último con `add_middleware`, así es el más externo: también la llevan el 413/415
de `LimitesDeSolicitud` y los errores de la app.

Un 500 no controlado lo responde `ServerErrorMiddleware`, que queda por fuera de cualquier
middleware de usuario y no pasaría por aquí. Por eso, si la app lanza antes de empezar la
respuesta, este middleware envía él mismo el 500 genérico (D2.1) con la cabecera y vuelve a
lanzar: `ServerErrorMiddleware` registra el error con su manejador y, como la respuesta ya
empezó, no envía otra. Ese registro ocurre ya fuera del contexto; para no perder la traza, aquí
se deja antes una línea con el id, el método y la ruta.
"""
import logging

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from catering.infrastructure.correlacion import CABECERA, establecer, valido_o_nuevo
from catering.presentation.api import errores_genericos as genericos
from catering.presentation.api.errores import respuesta_generica

logger = logging.getLogger(__name__)

_CABECERA_BYTES = CABECERA.lower().encode("latin-1")


def _leer_cabecera(scope: Scope) -> str | None:
    for clave, valor in scope.get("headers", ()):
        if clave.lower() == _CABECERA_BYTES:
            return valor.decode("latin-1")
    return None


class CorrelacionDeSolicitud:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        correlation_id = valido_o_nuevo(_leer_cabecera(scope))
        iniciada = False

        async def enviar(mensaje: Message) -> None:
            nonlocal iniciada
            if mensaje["type"] == "http.response.start":
                iniciada = True
                cabeceras = [(k, v) for k, v in mensaje.get("headers", []) if k.lower() != _CABECERA_BYTES]
                cabeceras.append((_CABECERA_BYTES, correlation_id.encode("latin-1")))
                mensaje = {**mensaje, "headers": cabeceras}
            await send(mensaje)

        with establecer(correlation_id):
            try:
                await self._app(scope, receive, enviar)
            except Exception as error:
                logger.error("Excepción no controlada en %s %s: %r", scope.get("method"), scope.get("path"), error)
                if not iniciada:
                    await respuesta_generica(genericos.ERROR_INTERNO)(scope, receive, enviar)
                raise
