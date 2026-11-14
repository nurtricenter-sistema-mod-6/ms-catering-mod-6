from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


# ---- Convención de nombres (A5, S27) ----
# En HTTP todos los nombres JSON son camelCase, igual que en los servicios .NET. Los eventos
# de integración no pasan por aquí: siguen en snake_case (M7).


class ModeloEntrada(BaseModel):
    """Cuerpo de una petición: solo acepta los nombres en camelCase."""

    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=False, validate_by_alias=True)


class ModeloSalida(BaseModel):
    """Cuerpo de una respuesta: se construye por nombre de atributo y se serializa en camelCase."""

    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, validate_by_alias=True, serialize_by_alias=True
    )


# ---- Shared ----

class DireccionRequest(ModeloEntrada):
    direccion: str
    referencia: str | None = None
    zona: str | None = None


# ---- Calendarios ----

class CrearCalendarioRequest(ModeloEntrada):
    paciente_id: UUID
    fecha_inicio: date
    fecha_fin: date
    direccion_inicial: DireccionRequest
    plan_nutricional_id: UUID | None = None


class EntregaResponse(ModeloSalida):
    id: UUID
    fecha: date
    estado: str
    direccion: str
    referencia: str | None
    zona: str | None
    tiene_etiqueta: bool
    # INC-3 opción A (D6): el paciente todavía no definió la dirección de este día.
    direccion_pendiente: bool = False
    # S23: null hasta que el registro se persiste; se devuelven en UTC-4 (-04:00).
    fecha_creacion: datetime | None = None
    fecha_modificacion: datetime | None = None


class DireccionHabitualResponse(ModeloSalida):
    id: UUID
    nombre: str
    direccion: str
    referencia: str | None
    zona: str | None
    es_principal: bool
    # S23: null hasta que el registro se persiste; se devuelven en UTC-4 (-04:00).
    fecha_creacion: datetime | None = None
    fecha_modificacion: datetime | None = None


class CalendarioResponse(ModeloSalida):
    id: UUID
    paciente_id: UUID
    # S22: contrato que originó el calendario (null si lo creó un admin por POST /calendarios).
    contrato_id: UUID | None = None
    fecha_inicio: date
    fecha_fin: date
    estado: str
    total_dias: int
    plan_nutricional_id: UUID | None
    entregas: list[EntregaResponse]
    direcciones_habituales: list[DireccionHabitualResponse]
    # S23: null hasta que el registro se persiste; se devuelven en UTC-4 (-04:00).
    fecha_creacion: datetime | None = None
    fecha_modificacion: datetime | None = None


# ---- Entregas ----

class CambiarDireccionRequest(ModeloEntrada):
    nueva_direccion: DireccionRequest


class MarcarSinEntregaRequest(ModeloEntrada):
    motivo: str | None = None


class AsignarDireccionHabitualRequest(ModeloEntrada):
    nombre_direccion: str


# ---- Direcciones habituales ----

class RegistrarDireccionHabitualRequest(ModeloEntrada):
    nombre: str
    direccion: DireccionRequest
    es_principal: bool = False


# ---- Verificación ----

class VerificarModificacionResponse(ModeloSalida):
    puede_modificar: bool
    dias_faltantes: int
