"""Puerto del reloj (S21): el "hoy" del negocio se calcula en America/La_Paz.

La lógica nunca llama a `date.today()` ni a `datetime.now()`: recibe un `Reloj` y en los tests se
inyecta uno fijo. Bolivia no tiene horario de verano, así que el desplazamiento es siempre -04:00.
"""
from abc import ABC, abstractmethod
from datetime import date, datetime
from zoneinfo import ZoneInfo

ZONA_NEGOCIO = ZoneInfo("America/La_Paz")


class Reloj(ABC):
    @abstractmethod
    def ahora(self) -> datetime:
        """Instante actual con zona horaria, expresado en la hora de La Paz (-04:00)."""

    def hoy_negocio(self) -> date:
        """Fecha de hoy en La Paz: la que usan la regla de 2 días y el corte D-1."""
        return self.ahora().astimezone(ZONA_NEGOCIO).date()
