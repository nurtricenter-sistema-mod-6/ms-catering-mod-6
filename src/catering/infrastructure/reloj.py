from datetime import datetime, timezone

from catering.application.reloj import ZONA_NEGOCIO, Reloj


class RelojSistema(Reloj):
    """Reloj real: toma el instante UTC del sistema y lo expresa en America/La_Paz."""

    def _ahora_utc(self) -> datetime:
        return datetime.now(timezone.utc)

    def ahora(self) -> datetime:
        return self._ahora_utc().astimezone(ZONA_NEGOCIO)
