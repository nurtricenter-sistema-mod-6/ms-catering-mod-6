"""S21: el "hoy" del negocio se calcula en America/La_Paz (UTC-4) con un reloj inyectable."""
from datetime import date, datetime, timedelta, timezone

from catering.application.reloj import Reloj, ZONA_NEGOCIO
from catering.infrastructure.reloj import RelojSistema


class _RelojSistemaEn(RelojSistema):
    """El reloj del sistema con el instante UTC fijado: se prueba la conversión, no la hora real."""

    def __init__(self, instante_utc: datetime) -> None:
        self._instante_utc = instante_utc

    def _ahora_utc(self) -> datetime:
        return self._instante_utc


def test_hoy_negocio_a_las_23_30_de_la_paz_sigue_siendo_el_dia_local():
    # Arrange: 2026-03-10 23:30 en La Paz son las 03:30 UTC del día 11.
    reloj = _RelojSistemaEn(datetime(2026, 3, 11, 3, 30, tzinfo=timezone.utc))

    # Act
    hoy = reloj.hoy_negocio()

    # Assert
    assert hoy == date(2026, 3, 10)


def test_ahora_devuelve_el_instante_con_desplazamiento_menos_cuatro():
    # Arrange
    reloj = _RelojSistemaEn(datetime(2026, 3, 11, 3, 30, tzinfo=timezone.utc))

    # Act
    ahora = reloj.ahora()

    # Assert
    assert ahora.utcoffset() == timedelta(hours=-4)
    assert ahora.isoformat() == "2026-03-10T23:30:00-04:00"


def test_reloj_sistema_cumple_el_puerto_y_usa_la_zona_de_la_paz():
    # Arrange / Act
    reloj = RelojSistema()

    # Assert
    assert isinstance(reloj, Reloj)
    assert ZONA_NEGOCIO.key == "America/La_Paz"
    assert reloj.ahora().utcoffset() == timedelta(hours=-4)
