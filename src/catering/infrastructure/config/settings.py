from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # S6 (R-8): lleva la contraseña de la base; sin valor por defecto, sin DATABASE_URL no arranca.
    database_url: str
    app_env: str = "development"
    log_level: str = "INFO"

    # D2.1: un cuerpo mayor responde 413 SOLICITUD_DEMASIADO_GRANDE. 1 MiB sobra para
    # cualquier petición de la API (la más grande es la creación de un calendario).
    max_tamano_solicitud_bytes: int = 1_048_576

    # Service Discovery (Consul). Vacío = no se registra (desarrollo local y tests).
    servicio_nombre: str = "ms-catering"
    servicio_puerto: int = 8000
    consul_url: str = ""
    # R-19: dirección que se anuncia en Consul. Vacío = la IP del hostname (o 127.0.0.1 si no resuelve).
    servicio_direccion: str = ""
    # R-1: cada cuánto se comprueba que el registro siga en Consul (y se rehace si se perdió).
    consul_reregistro_segundos: float = 10.0

    # Broker (RabbitMQ). Vacío = no arrancan ni el relay del outbox ni el consumidor.
    rabbitmq_url: str = ""
    rabbitmq_exchange: str = "nurtricenter.events"
    rabbitmq_cola: str = "ms-catering.eventos"
    outbox_intervalo_segundos: float = 2.0

    # Corte D-1: a partir de esta hora de La Paz se confirman las entregas de mañana
    # (`entregas_del_dia.confirmadas`). El job revisa cada `corte_intervalo_segundos`.
    corte_hora: str = "18:00"
    corte_intervalo_segundos: float = 60.0

    # Seguridad: el token lo emite el api-gateway; aquí se valida con el mismo secreto e issuer.
    # S2: activada por defecto. Apagarla exige AUTH_HABILITADA=false explícito (solo desarrollo).
    auth_habilitada: bool = True
    # S6 (R-8): sin valor por defecto; con la autenticación activada, falta JWT_SECRET => no arranca.
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "nurtricenter-gateway"
    jwt_audience: str = "nurtricenter-api"

    @model_validator(mode="after")
    def _exigir_secreto_jwt(self) -> "Settings":
        if self.auth_habilitada and not self.jwt_secret.strip():
            raise ValueError("Falta JWT_SECRET: el secreto del JWT no tiene valor por defecto (S6).")
        return self


settings = Settings()
