from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel


# ---- Shared ----

class DireccionRequest(BaseModel):
    direccion: str
    referencia: str | None = None
    zona: str | None = None


# ---- Calendarios ----

class CrearCalendarioRequest(BaseModel):
    paciente_id: UUID
    fecha_inicio: date
    fecha_fin: date
    direccion_inicial: DireccionRequest
    plan_nutricional_id: UUID | None = None


class EntregaResponse(BaseModel):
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


class DireccionHabitualResponse(BaseModel):
    id: UUID
    nombre: str
    direccion: str
    referencia: str | None
    zona: str | None
    es_principal: bool
    # S23: null hasta que el registro se persiste; se devuelven en UTC-4 (-04:00).
    fecha_creacion: datetime | None = None
    fecha_modificacion: datetime | None = None


class CalendarioResponse(BaseModel):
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

class CambiarDireccionRequest(BaseModel):
    nueva_direccion: DireccionRequest


class MarcarSinEntregaRequest(BaseModel):
    motivo: str | None = None


class AsignarDireccionHabitualRequest(BaseModel):
    nombre_direccion: str


# ---- Direcciones habituales ----

class RegistrarDireccionHabitualRequest(BaseModel):
    nombre: str
    direccion: DireccionRequest
    es_principal: bool = False


# ---- Verificación ----

class VerificarModificacionResponse(BaseModel):
    puede_modificar: bool
    dias_faltantes: int
