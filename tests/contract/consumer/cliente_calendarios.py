"""Cliente HTTP de `app-paciente`, el consumer simulado de ms-catering.

Representa la app móvil del paciente (HU-25: "consultar mi calendario de
entregas desde la app"). En un sistema real viviría en el repositorio de la app;
aquí se incluye para que el contrato se genere a partir de **código cliente
real**, no de una petición escrita a mano en el test.

La app envía el JWT del paciente (S2): ms-catering responde 401 sin él.
"""
from uuid import UUID

import httpx


class CalendarioNoEncontrado(Exception):
    """ms-catering respondió 400 `CALENDARIO_NO_ENCONTRADO` (D2: el 404 es solo para un path)."""


def _no_encontrado(respuesta: httpx.Response) -> bool:
    return (
        respuesta.status_code == 400
        and respuesta.json().get("codigo") == "CALENDARIO_NO_ENCONTRADO"
    )


class ClienteCalendarios:
    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = str(base_url).rstrip("/")
        self._cabeceras = {"Accept": "application/json", "Authorization": f"Bearer {token}"}

    async def obtener_calendario(self, calendario_id: UUID) -> dict:
        async with httpx.AsyncClient(base_url=self._base_url) as client:
            respuesta = await client.get(
                f"/calendarios/{calendario_id}", headers=self._cabeceras
            )
        if _no_encontrado(respuesta):
            raise CalendarioNoEncontrado(str(calendario_id))
        respuesta.raise_for_status()
        return respuesta.json()

    async def obtener_calendario_paciente(self, paciente_id: UUID) -> dict:
        async with httpx.AsyncClient(base_url=self._base_url) as client:
            respuesta = await client.get(
                f"/calendarios/paciente/{paciente_id}", headers=self._cabeceras
            )
        if _no_encontrado(respuesta):
            raise CalendarioNoEncontrado(str(paciente_id))
        respuesta.raise_for_status()
        return respuesta.json()
