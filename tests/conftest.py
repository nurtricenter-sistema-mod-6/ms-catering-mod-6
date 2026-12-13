"""Fixtures compartidas por la suite de pruebas UNITARIAS.

Se divide en dos bloques:

1. **Builders de dominio** — construyen objetos reales del modelo para no repetir
   el mismo armado en cada test.
2. **Mocks de los puertos** — dobles de prueba que sustituyen al repositorio.

Las pruebas de integración (`tests/integration/`) **no** usan nada de aquí: tienen
su propio `conftest.py` y trabajan sin dobles, contra PostgreSQL real.
"""

import os

# S6 (R-8): la configuración no trae secreto del JWT. Los tests usan uno propio, fijado antes de
# importar `settings` (se instancia al importarse).
os.environ.setdefault("JWT_SECRET", "secreto-de-pruebas-de-al-menos-32-bytes-de-largo")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://postgres:pruebas@localhost:5433/db_catering")


from datetime import date, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from catering.domain.model import (
    CalendarioEntrega,
    DireccionEntrega,
    Entrega,
    EstadoCalendario,
)
from catering.domain.model.calendario_entrega import DURACIONES_PERMITIDAS
from catering.domain.repositories import CalendarioEntregaRepository

# Fechas fijas: los tests nunca deben depender de "hoy", o dejarían de ser
# deterministas y fallarían en función del día en que se ejecuten.
FECHA_INICIO = date(2026, 1, 1)
FECHA_FIN = date(2026, 1, 15)

# Fecha de solicitud con anticipación de sobra para cualquier día del calendario
# por defecto (la regla exige >= 2 días; aquí hay 12 o más).
FECHA_SOLICITUD_VALIDA = date(2025, 12, 20)


# ---------------------------------------------------------------------------
# Builders de dominio
# ---------------------------------------------------------------------------

@pytest.fixture
def direccion_domicilio() -> DireccionEntrega:
    """Dirección de entrega válida de referencia (la inicial del calendario)."""
    return DireccionEntrega(
        direccion="Av. Banzer 123",
        referencia="Portón verde",
        zona="Equipetrol",
    )


@pytest.fixture
def direccion_trabajo() -> DireccionEntrega:
    """Segunda dirección válida, distinta de la inicial."""
    return DireccionEntrega(
        direccion="Calle Libertad 456, piso 3",
        referencia="Oficina 3B",
        zona="Centro",
    )


@pytest.fixture
def construir_calendario(direccion_domicilio):
    """Factory de CalendarioEntrega.

    Por defecto devuelve un calendario ACTIVO del 2026-01-01 al 2026-01-15
    (15 entregas PROGRAMADAS en la dirección de domicilio). Los parámetros
    permiten variar solo lo que el test necesita:

        cal = construir_calendario()                                   # 15 días, activo
        cal = construir_calendario(fecha_fin=date(2026, 1, 1))         # un solo día
        cal = construir_calendario(estado=EstadoCalendario.CANCELADO)  # no modificable
        cal = construir_calendario(plan_nutricional_id=uuid4())

    `crear` exige 15 o 30 días (I-C1). Un rango más corto, útil para no repetir días
    en un test, se arma rehidratando por el constructor (que no valida), igual que PAUSADO:
    ese calendario no trae el evento CalendarioEntregaCreado.
    """

    def _construir(
        fecha_inicio: date = FECHA_INICIO,
        fecha_fin: date = FECHA_FIN,
        estado: EstadoCalendario = EstadoCalendario.ACTIVO,
        plan_nutricional_id=None,
    ) -> CalendarioEntrega:
        if (fecha_fin - fecha_inicio).days + 1 in DURACIONES_PERMITIDAS:
            calendario = CalendarioEntrega.crear(
                paciente_id=uuid4(),
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
                direccion_default=direccion_domicilio,
                plan_nutricional_id=plan_nutricional_id,
            )
        else:
            calendario_id = uuid4()
            calendario = CalendarioEntrega(
                id=calendario_id,
                paciente_id=uuid4(),
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
                estado=EstadoCalendario.ACTIVO,
                entregas=[
                    Entrega.crear(
                        calendario_id=calendario_id,
                        fecha=fecha_inicio + timedelta(days=i),
                        direccion=direccion_domicilio,
                        plan_nutricional_id=plan_nutricional_id,
                    )
                    for i in range((fecha_fin - fecha_inicio).days + 1)
                ],
                direcciones_habituales=[],
                dias_sin_entrega=[],
                plan_nutricional_id=plan_nutricional_id,
            )
        # El estado se cambia al final: un calendario no ACTIVO ya no admite cambios.
        if estado is EstadoCalendario.CANCELADO:
            calendario.cancelar_calendario(FECHA_SOLICITUD_VALIDA)
        elif estado is EstadoCalendario.COMPLETADO:
            calendario.completar_calendario()
        elif estado is EstadoCalendario.PAUSADO:
            # PAUSADO no tiene método de dominio que lleve a él: solo puede llegar
            # rehidratado desde el repositorio, por el constructor (que no valida).
            calendario = CalendarioEntrega(
                id=calendario.id,
                paciente_id=calendario.paciente_id,
                fecha_inicio=calendario.fecha_inicio,
                fecha_fin=calendario.fecha_fin,
                estado=EstadoCalendario.PAUSADO,
                entregas=calendario.entregas,
                direcciones_habituales=[],
                dias_sin_entrega=[],
                plan_nutricional_id=calendario.plan_nutricional_id,
            )
        return calendario

    return _construir


# ---------------------------------------------------------------------------
# Mocks de los puertos (interfaces ABC definidas en el dominio)
# ---------------------------------------------------------------------------

@pytest.fixture
def calendario_repo_mock() -> AsyncMock:
    """Doble de CalendarioEntregaRepository (guardar / obtener_por_id / ...)."""
    return AsyncMock(spec=CalendarioEntregaRepository)
