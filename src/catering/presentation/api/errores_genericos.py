"""Catálogo común de códigos y mensajes genéricos (REGLAS-MINIMAS §2.2, D2.1).

Son idénticos en todos los servicios del sistema: el cliente interpreta `codigo` y puede
mostrar `mensaje` sin depender de qué servicio respondió. Un error de negocio tiene su
propio código en el dominio; aquí solo están los que no pertenecen a ninguna regla.
"""
from dataclasses import dataclass

from pydantic.alias_generators import to_camel


@dataclass(frozen=True)
class ErrorGenerico:
    status: int
    codigo: str
    mensaje: str


ERROR_INTERNO = ErrorGenerico(
    500, "ERROR_INTERNO", "Ocurrió un error interno. Intente nuevamente o contacte al administrador."
)
SERVICIO_NO_DISPONIBLE = ErrorGenerico(
    503,
    "SERVICIO_NO_DISPONIBLE",
    "El servicio no está disponible en este momento. Intente nuevamente en unos segundos.",
)
CONFLICTO_DE_DATOS = ErrorGenerico(
    409, "CONFLICTO_DE_DATOS", "La operación entra en conflicto con datos existentes."
)
CONFLICTO_DE_CONCURRENCIA = ErrorGenerico(
    409,
    "CONFLICTO_DE_CONCURRENCIA",
    "El recurso fue modificado por otra operación. Consúltelo de nuevo e intente otra vez.",
)
SOLICITUD_INVALIDA = ErrorGenerico(400, "SOLICITUD_INVALIDA", "La solicitud no es válida.")
VALOR_INVALIDO = ErrorGenerico(400, "VALOR_INVALIDO", "Un valor de la solicitud no es válido.")
DATO_FUERA_DE_RANGO = ErrorGenerico(
    400, "DATO_FUERA_DE_RANGO", "Un valor de la solicitud excede la longitud o el rango permitido."
)
SOLICITUD_DEMASIADO_GRANDE = ErrorGenerico(
    413, "SOLICITUD_DEMASIADO_GRANDE", "La solicitud supera el tamaño máximo permitido."
)
TIPO_DE_CONTENIDO_NO_SOPORTADO = ErrorGenerico(
    415, "TIPO_DE_CONTENIDO_NO_SOPORTADO", "El tipo de contenido de la solicitud no está soportado."
)
RECURSO_NO_ENCONTRADO = ErrorGenerico(404, "RECURSO_NO_ENCONTRADO", "El recurso solicitado no existe.")
METODO_NO_PERMITIDO = ErrorGenerico(
    405, "METODO_NO_PERMITIDO", "El método HTTP no está permitido en este recurso."
)
NO_AUTENTICADO = ErrorGenerico(
    401, "NO_AUTENTICADO", "Se requiere un token válido emitido por el API Gateway."
)
ACCESO_DENEGADO = ErrorGenerico(403, "ACCESO_DENEGADO", "No tiene permiso para realizar esta operación.")
DEMASIADAS_SOLICITUDES = ErrorGenerico(
    429, "DEMASIADAS_SOLICITUDES", "Se superó el límite de solicitudes. Intente nuevamente en un minuto."
)

# Lo que responde un `HTTPException` sin código propio (ruta inexistente, 405, 413…).
POR_STATUS: dict[int, ErrorGenerico] = {
    error.status: error
    for error in (
        SOLICITUD_INVALIDA,
        NO_AUTENTICADO,
        ACCESO_DENEGADO,
        RECURSO_NO_ENCONTRADO,
        METODO_NO_PERMITIDO,
        CONFLICTO_DE_DATOS,
        SOLICITUD_DEMASIADO_GRANDE,
        TIPO_DE_CONTENIDO_NO_SOPORTADO,
        DEMASIADAS_SOLICITUDES,
        ERROR_INTERNO,
        SERVICIO_NO_DISPONIBLE,
    )
}


def campo_en_camel_case(nombre: str) -> str:
    """El `{campo}` de los mensajes va en camelCase, como los nombres JSON en HTTP (A5)."""
    return to_camel(nombre)


def mensaje_campo_invalido(campo: str) -> str:
    return f"El campo '{campo_en_camel_case(campo)}' no tiene un valor válido."


def mensaje_id_invalido(campo: str) -> str:
    return f"El identificador '{campo_en_camel_case(campo)}' no tiene un formato válido."
