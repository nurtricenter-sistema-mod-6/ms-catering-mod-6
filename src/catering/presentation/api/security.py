"""Seguridad de endpoints: valida el JWT emitido por el api-gateway, el rol y la pertenencia.

El gateway firma el token (HS256) con el secreto compartido y pone el rol en el claim `rol`.
Validarlo también aquí evita que alguien se salte el gateway llamando directo al puerto del servicio.
La autenticación está activada por defecto (S2); apagarla exige `AUTH_HABILITADA=false`.

Pertenencia (S4, INC-2 opción A): con rol `paciente`, el claim `paciente_id` identifica al
paciente; un recurso de otro paciente, o un token de paciente sin ese claim, responde 403.

S27 (D2.1): todo 401 y todo 403 llevan el mensaje fijo del catálogo común; el motivo concreto
solo va al log, para no revelar si el token, el rol o el recurso fueron el problema.
"""
import logging
from collections.abc import Callable, Iterable
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from catering.infrastructure.config import settings
from catering.presentation.api import errores_genericos as genericos
from catering.presentation.api.errores import ErrorHttp

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)
_METODOS_LECTURA = {"GET", "HEAD", "OPTIONS"}
ROL_PACIENTE = "paciente"


def _no_autorizado(motivo: str) -> ErrorHttp:
    logger.info("401: %s", motivo)
    return ErrorHttp(
        status.HTTP_401_UNAUTHORIZED,
        genericos.NO_AUTENTICADO.codigo,
        genericos.NO_AUTENTICADO.mensaje,
        {"WWW-Authenticate": "Bearer"},
    )


def _acceso_denegado(motivo: str) -> ErrorHttp:
    logger.info("403: %s", motivo)
    return ErrorHttp(
        status.HTTP_403_FORBIDDEN, genericos.ACCESO_DENEGADO.codigo, genericos.ACCESO_DENEGADO.mensaje
    )


def validar_token(token: str) -> dict:
    try:
        return jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["sub", "exp", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError:
        raise _no_autorizado("El token expiró")
    except jwt.InvalidTokenError:
        raise _no_autorizado("Token inválido")


def proteger(lectura: Iterable[str], escritura: Iterable[str]) -> Callable:
    """Dependencia de router: GET admite los roles de `lectura`; POST/PATCH/DELETE, los de `escritura`.

    Deja los claims validados en `request.state.usuario` para que los endpoints comprueben la
    pertenencia (`usuario_actual`).
    """
    roles_lectura, roles_escritura = frozenset(lectura), frozenset(escritura)

    def dependencia(
        request: Request,
        credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> dict | None:
        if not settings.auth_habilitada:
            return None
        if credenciales is None:
            raise _no_autorizado("Falta el header Authorization: Bearer <token>")
        payload = validar_token(credenciales.credentials)
        permitidos = roles_lectura if request.method in _METODOS_LECTURA else roles_escritura
        rol = payload.get("rol")
        # Decisión 8A (L28) y S8: un claim `rol` que no es texto (lista, objeto) no es ningún
        # rol → 403, también si la lista trae un rol permitido.
        if not isinstance(rol, str) or rol not in permitidos:
            raise _acceso_denegado(f"El rol '{rol}' no puede realizar esta operación")
        request.state.usuario = payload
        return payload

    return dependencia


def usuario_actual(request: Request) -> dict | None:
    """Claims del token validado por `proteger`; `None` si la autenticación está apagada."""
    return getattr(request.state, "usuario", None)


def paciente_del_token(usuario: dict | None) -> UUID | None:
    """`paciente_id` del token si el rol es `paciente`; `None` para el personal o sin auth.

    Un token de paciente sin `paciente_id` válido no puede probar pertenencia: 403.
    """
    if usuario is None or usuario.get("rol") != ROL_PACIENTE:
        return None
    valor = usuario.get("paciente_id")
    if not isinstance(valor, str):
        raise _acceso_denegado("El token de paciente no trae el claim 'paciente_id'")
    try:
        return UUID(valor)
    except ValueError:
        raise _acceso_denegado("El claim 'paciente_id' del token no es un identificador válido")


def verificar_pertenencia(usuario: dict | None, paciente_id_del_recurso: UUID) -> None:
    """Con rol `paciente`, el recurso debe ser suyo; el personal y el modo sin auth no se restringen."""
    paciente_id = paciente_del_token(usuario)
    if paciente_id is not None and paciente_id != paciente_id_del_recurso:
        raise _acceso_denegado("El recurso pertenece a otro paciente")
