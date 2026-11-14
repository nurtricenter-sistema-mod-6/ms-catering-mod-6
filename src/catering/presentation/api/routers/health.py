"""Health check que usa Consul (H2): la instancia está sana si llega a su base y a su broker.

Responde 200 o 503 con un único formato JSON, el mismo en todos los servicios:
`{"estado": "DISPONIBLE"|"NO_DISPONIBLE", "componentes": [{"nombre", "estado"}]}`, sin
descripciones ni excepciones (el motivo va al log).

- `baseDeDatos`: `SELECT 1` con la misma sesión que usan los endpoints.
- `broker`: solo si `RABBITMQ_URL` está configurado (sin él no arrancan ni el relay del outbox
  ni el consumidor, así que no hay broker del que depender): se abre y se cierra una conexión.
"""
import logging

import aio_pika
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from catering.infrastructure.config import settings
from catering.infrastructure.persistence.database import get_db_session

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

DISPONIBLE = "DISPONIBLE"
NO_DISPONIBLE = "NO_DISPONIBLE"
_TIMEOUT_BROKER_SEGUNDOS = 3


async def _base_disponible(session: AsyncSession) -> bool:
    try:
        await session.execute(text("SELECT 1"))
    except Exception as error:  # noqa: BLE001 — cualquier fallo es "base no disponible"
        logger.warning("Health: base de datos no disponible (%r)", error)
        return False
    return True


async def _broker_disponible(url: str) -> bool:
    try:
        conexion = await aio_pika.connect(url, timeout=_TIMEOUT_BROKER_SEGUNDOS)
    except Exception as error:  # noqa: BLE001 — cualquier fallo es "broker no disponible"
        logger.warning("Health: RabbitMQ no disponible (%r)", error)
        return False
    await conexion.close()
    return True


def url_del_broker() -> str:
    """URL de RabbitMQ que se comprueba; las pruebas la sustituyen con `dependency_overrides`."""
    return settings.rabbitmq_url


@router.get("/health")
async def health(
    session: AsyncSession = Depends(get_db_session, scope="function"),
    broker: str = Depends(url_del_broker),
) -> JSONResponse:
    componentes = [("baseDeDatos", await _base_disponible(session))]
    if broker:
        componentes.append(("broker", await _broker_disponible(broker)))
    sano = all(disponible for _, disponible in componentes)
    return JSONResponse(
        status_code=200 if sano else 503,
        content={
            "estado": DISPONIBLE if sano else NO_DISPONIBLE,
            "componentes": [
                {"nombre": nombre, "estado": DISPONIBLE if disponible else NO_DISPONIBLE}
                for nombre, disponible in componentes
            ],
        },
    )
