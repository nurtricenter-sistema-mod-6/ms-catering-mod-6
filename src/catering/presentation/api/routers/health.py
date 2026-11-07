from fastapi import APIRouter, Depends, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from catering.infrastructure.persistence.database import get_db_session
from catering.presentation.api.errores import MENSAJE_SERVICIO_NO_DISPONIBLE, ErrorHttp

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(
    session: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, str]:
    """Health check que usa Consul: la instancia está sana si responde y llega a su base de datos."""
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        raise ErrorHttp(
            status.HTTP_503_SERVICE_UNAVAILABLE, "SERVICIO_NO_DISPONIBLE", MENSAJE_SERVICIO_NO_DISPONIBLE
        )
    return {"status": "ok", "servicio": "ms-catering"}
