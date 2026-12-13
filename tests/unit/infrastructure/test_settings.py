"""S6 (R-8): el secreto del JWT no tiene valor por defecto.

Con la autenticación activada (S2) y sin `JWT_SECRET`, la configuración no carga y el servicio no
arranca: nunca valida tokens con un secreto conocido.
"""
import pytest
from pydantic import ValidationError

from catering.infrastructure.config.settings import Settings


def test_sin_jwt_secret_y_con_autenticacion_la_configuracion_no_carga(monkeypatch):
    # Arrange
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("AUTH_HABILITADA", raising=False)

    # Act / Assert
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(_env_file=None)


def test_sin_autenticacion_no_exige_jwt_secret(monkeypatch):
    # Arrange
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setenv("AUTH_HABILITADA", "false")

    # Act
    configuracion = Settings(_env_file=None)

    # Assert
    assert configuracion.jwt_secret == ""


def test_con_jwt_secret_la_configuracion_lo_toma(monkeypatch):
    # Arrange
    monkeypatch.setenv("JWT_SECRET", "secreto-de-la-prueba")

    # Act
    configuracion = Settings(_env_file=None)

    # Assert
    assert configuracion.jwt_secret == "secreto-de-la-prueba"


def test_sin_database_url_la_configuracion_no_carga(monkeypatch):
    # Arrange: S6, la URL de la base lleva la contraseña y no tiene valor por defecto
    monkeypatch.delenv("DATABASE_URL", raising=False)

    # Act / Assert
    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None)


def test_con_database_url_la_configuracion_la_toma(monkeypatch):
    # Arrange
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h:1/db")

    # Act
    configuracion = Settings(_env_file=None)

    # Assert
    assert configuracion.database_url == "postgresql+asyncpg://u:p@h:1/db"
