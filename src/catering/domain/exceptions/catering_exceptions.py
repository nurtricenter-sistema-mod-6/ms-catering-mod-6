from datetime import date
from uuid import UUID


class CateringDomainError(Exception):
    """Regla de negocio incumplida. `codigo` viaja en el cuerpo de error `{codigo, mensaje}` (S19)."""

    codigo = "REGLA_DE_NEGOCIO"


class AnticipacionInsuficienteError(CateringDomainError):
    codigo = "ANTICIPACION_INSUFICIENTE"

    def __init__(self, fecha_entrega: date, fecha_solicitud: date, dias_requeridos: int = 2):
        super().__init__(
            f"Se requieren al menos {dias_requeridos} días de anticipación. "
            f"Fecha solicitada: {fecha_entrega}, fecha de solicitud: {fecha_solicitud}."
        )


class EntregaNoEncontradaError(CateringDomainError):
    codigo = "ENTREGA_NO_ENCONTRADA"

    def __init__(self, fecha: date):
        super().__init__(f"No existe una entrega programada para la fecha {fecha}.")


class EntregaNoModificableError(CateringDomainError):
    codigo = "ENTREGA_NO_MODIFICABLE"

    def __init__(self, fecha: date, estado: str):
        super().__init__(
            f"La entrega del {fecha} no puede modificarse porque su estado es '{estado}'."
        )


class CalendarioInactivoError(CateringDomainError):
    codigo = "CALENDARIO_INACTIVO"

    def __init__(self, estado: str):
        super().__init__(f"El calendario no está activo (estado actual: '{estado}').")


class DireccionHabitualDuplicadaError(CateringDomainError):
    codigo = "DIRECCION_HABITUAL_DUPLICADA"

    def __init__(self, nombre: str):
        super().__init__(f"Ya existe una dirección habitual con el nombre '{nombre}'.")


class FechaFueraDeRangoError(CateringDomainError):
    codigo = "FECHA_FUERA_DE_RANGO"

    def __init__(self, fecha: date, fecha_inicio: date, fecha_fin: date):
        super().__init__(
            f"La fecha {fecha} está fuera del rango del calendario "
            f"({fecha_inicio} – {fecha_fin})."
        )


class CalendarioNoEncontradoError(CateringDomainError):
    codigo = "CALENDARIO_NO_ENCONTRADO"

    def __init__(self, id: UUID):
        super().__init__(f"No se encontró un calendario con id '{id}'.")


class DireccionHabitualNoEncontradaError(CateringDomainError):
    codigo = "DIRECCION_HABITUAL_NO_ENCONTRADA"

    def __init__(self, nombre: str):
        super().__init__(f"No existe una dirección habitual con el nombre '{nombre}'.")


class PacienteNoEncontradoError(CateringDomainError):
    """El BC de Pacientes no reconoce al paciente (respuesta 404 de ms-pacientes)."""

    codigo = "PACIENTE_NO_ENCONTRADO"

    def __init__(self, paciente_id: UUID):
        super().__init__(f"No se encontró un paciente con id '{paciente_id}' en ms-pacientes.")


# --- Creación del calendario (I-C1, I-C2; S17) y saga de catering (S22) -------------------


class DuracionInvalidaError(CateringDomainError):
    """I-C1 (RN-01b): un calendario de catering cubre 15 o 30 días."""

    codigo = "DURACION_INVALIDA"

    def __init__(self, dias: int | None = None):
        # `dias` es None cuando el contrato trae una duración que ni siquiera es un número.
        pedido = f" (se pidieron {dias})" if dias is not None else " (no es un número entero)"
        super().__init__(f"La duración del calendario debe ser de 15 o 30 días{pedido}.")


class FechasInvalidasError(CateringDomainError):
    """I-C2: la fecha de fin no es anterior a la de inicio."""

    codigo = "FECHAS_INVALIDAS"

    def __init__(self, fecha_inicio: date, fecha_fin: date):
        super().__init__(
            f"La fecha de fin ({fecha_fin}) no puede ser anterior a la de inicio ({fecha_inicio})."
        )


class FechaFueraDelRangoAdmitidoError(CateringDomainError):
    """I-C2 (decisión 7A, L28): las fechas del calendario están en el rango que admite el dominio."""

    codigo = "FECHA_FUERA_DEL_RANGO_ADMITIDO"

    def __init__(self, fecha: date, fecha_minima: date, fecha_maxima: date):
        super().__init__(
            f"La fecha {fecha} está fuera del rango admitido ({fecha_minima} a {fecha_maxima})."
        )


class FechaInicioIlegibleError(CateringDomainError):
    """S22: el contrato trae una fecha de inicio ilegible; se responde a la saga igual."""

    codigo = "FECHA_INICIO_ILEGIBLE"

    def __init__(self, detalle: str):
        # L30: el texto de este motivo viaja en calendario.rechazado y no cambia.
        super().__init__(f"La fecha de inicio no es una fecha válida ({detalle}).")


class IdInvalidoError(CateringDomainError):
    """D6 y D2.1: un identificador vacío (UUID nulo) no identifica nada."""

    codigo = "ID_INVALIDO"

    def __init__(self, campo: str):
        # El campo va en camelCase, como en los nombres JSON de HTTP (A5).
        partes = campo.split("_")
        campo_camel = partes[0] + "".join(parte.capitalize() for parte in partes[1:])
        super().__init__(f"El identificador '{campo_camel}' no tiene un formato válido.")


class PacienteSinCalendarioActivoError(CateringDomainError):
    """El paciente no tiene un calendario activo (no es un id de calendario inexistente)."""

    codigo = "PACIENTE_SIN_CALENDARIO_ACTIVO"

    def __init__(self, paciente_id: UUID):
        super().__init__(f"El paciente '{paciente_id}' no tiene un calendario activo.")


class CalendarioSolapadoError(CateringDomainError):
    """I-C3: un paciente tiene a lo sumo un calendario activo; otro se solaparía con él."""

    codigo = "CALENDARIO_SOLAPADO"

    def __init__(self, paciente_id: UUID, calendario_existente_id: UUID):
        super().__init__(
            f"El paciente '{paciente_id}' ya tiene el calendario activo '{calendario_existente_id}'."
        )


class ContratoAnuladoError(CateringDomainError):
    """S22 (decisión 2A, L28): el contrato se anuló antes de que llegara su contratación."""

    codigo = "CONTRATO_ANULADO"

    def __init__(self, contrato_id: UUID):
        super().__init__(f"El contrato '{contrato_id}' ya fue anulado; no se crea su calendario.")
