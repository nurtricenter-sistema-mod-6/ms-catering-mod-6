"""Límites de la solicitud antes de llegar al endpoint (S27, D2.1).

- Un cuerpo mayor que el máximo responde 413 `SOLICITUD_DEMASIADO_GRANDE`.
- Un cuerpo que no es JSON (`application/json` o `+json`) responde 415
  `TIPO_DE_CONTENIDO_NO_SOPORTADO`: la API solo recibe JSON.

Es un middleware ASGI puro: corta con `Content-Length` sin leer el cuerpo y, si el
cliente lo manda por partes, cuenta los bytes a medida que el endpoint los lee.
"""
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from catering.presentation.api import errores_genericos as genericos
from catering.presentation.api.errores import respuesta_generica


def _cabecera(scope: Scope, nombre: bytes) -> str | None:
    for clave, valor in scope.get("headers", ()):
        if clave.lower() == nombre:
            return valor.decode("latin-1")
    return None


def _es_json(tipo_de_contenido: str | None) -> bool:
    if not tipo_de_contenido:
        return False
    tipo = tipo_de_contenido.split(";", 1)[0].strip().lower()
    return tipo == "application/json" or (tipo.startswith("application/") and tipo.endswith("+json"))


class LimitesDeSolicitud:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        longitud = _cabecera(scope, b"content-length")
        por_partes = _cabecera(scope, b"transfer-encoding") is not None
        tiene_cuerpo = por_partes or (longitud is not None and longitud.strip() not in ("", "0"))

        if longitud is not None and longitud.strip().isdigit() and int(longitud) > self._max_bytes:
            await respuesta_generica(genericos.SOLICITUD_DEMASIADO_GRANDE)(scope, receive, send)
            return
        if tiene_cuerpo and not _es_json(_cabecera(scope, b"content-type")):
            await respuesta_generica(genericos.TIPO_DE_CONTENIDO_NO_SOPORTADO)(scope, receive, send)
            return

        leidos = 0

        async def recibir_con_limite() -> Message:
            nonlocal leidos
            mensaje = await receive()
            if mensaje["type"] == "http.request":
                leidos += len(mensaje.get("body", b""))
                if leidos > self._max_bytes:
                    # FastAPI vuelve a lanzar un HTTPException que surge al leer el cuerpo.
                    raise HTTPException(status_code=413)
            return mensaje

        await self._app(scope, recibir_con_limite, send)
