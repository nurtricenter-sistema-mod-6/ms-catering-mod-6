"""Dependencia `proteger`: valida el JWT del api-gateway y el rol según el método HTTP.

Se invoca la dependencia directamente con un `Request` construido a mano: no se levanta cliente HTTP.
"""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request

from catering.infrastructure.config import settings
from catering.infrastructure.config.settings import Settings
from catering.presentation.api.errores import ErrorHttp
from catering.presentation.api.security import (
    paciente_del_token,
    proteger,
    usuario_actual,
    verificar_pertenencia,
)

dependencia = proteger(
    lectura=("admin", "nutricionista", "paciente"), escritura=("admin", "nutricionista")
)


@pytest.fixture(autouse=True)
def auth_habilitada(monkeypatch):
    monkeypatch.setattr(settings, "auth_habilitada", True)


def _request(metodo: str) -> Request:
    return Request({"type": "http", "method": metodo, "path": "/calendarios", "headers": []})


def _credenciales(secreto: str | None = None, **claims) -> HTTPAuthorizationCredentials:
    payload = {
        "sub": "u",
        "rol": "nutricionista",
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    } | claims
    token = jwt.encode(payload, secreto or settings.jwt_secret, algorithm="HS256")
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def test_sin_token_devuelve_401():
    # Act / Assert
    with pytest.raises(HTTPException) as error:
        dependencia(_request("GET"), None)
    assert error.value.status_code == 401


def test_token_valido_con_rol_permitido_devuelve_los_claims():
    # Act
    claims = dependencia(_request("POST"), _credenciales())

    # Assert
    assert claims["rol"] == "nutricionista"


def test_paciente_puede_leer():
    # Act
    claims = dependencia(_request("GET"), _credenciales(rol="paciente"))

    # Assert
    assert claims["rol"] == "paciente"


def test_paciente_no_puede_escribir_devuelve_403():
    # Act / Assert
    with pytest.raises(HTTPException) as error:
        dependencia(_request("POST"), _credenciales(rol="paciente"))
    assert error.value.status_code == 403


def test_token_expirado_devuelve_401():
    # Arrange
    vencido = _credenciales(exp=datetime.now(timezone.utc) - timedelta(minutes=1))

    # Act / Assert
    with pytest.raises(HTTPException) as error:
        dependencia(_request("GET"), vencido)
    assert error.value.status_code == 401


def test_token_de_otro_emisor_devuelve_401():
    # Act / Assert
    with pytest.raises(HTTPException) as error:
        dependencia(_request("GET"), _credenciales(iss="otro-emisor"))
    assert error.value.status_code == 401


def test_token_para_otra_audiencia_devuelve_401():
    # Arrange
    credenciales = _credenciales(aud="otra-api")

    # Act / Assert
    with pytest.raises(HTTPException) as error:
        dependencia(_request("GET"), credenciales)
    assert error.value.status_code == 401


def test_token_firmado_con_otro_secreto_devuelve_401():
    # Act / Assert
    with pytest.raises(HTTPException) as error:
        dependencia(_request("GET"), _credenciales(secreto="otro-secreto-de-al-menos-32-bytes!!"))
    assert error.value.status_code == 401


def test_con_auth_deshabilitada_no_exige_token(monkeypatch):
    # Arrange
    monkeypatch.setattr(settings, "auth_habilitada", False)

    # Act / Assert
    assert dependencia(_request("POST"), None) is None


# ---------------------------------------------------------------------------
# S2 — autenticación activada por defecto; S19 — códigos del cuerpo de error
# ---------------------------------------------------------------------------

def test_la_configuracion_por_defecto_activa_la_autenticacion(monkeypatch):
    # Arrange — sin variable de entorno ni .env: el valor por defecto decide
    monkeypatch.delenv("AUTH_HABILITADA", raising=False)

    # Act
    configuracion = Settings(_env_file=None)

    # Assert
    assert configuracion.auth_habilitada is True


def test_sin_token_lleva_el_codigo_no_autenticado_y_la_cabecera_bearer():
    # Act / Assert
    with pytest.raises(ErrorHttp) as error:
        dependencia(_request("GET"), None)
    assert error.value.codigo == "NO_AUTENTICADO"
    assert error.value.headers == {"WWW-Authenticate": "Bearer"}


def test_rol_no_permitido_lleva_el_codigo_acceso_denegado():
    # Act / Assert
    with pytest.raises(ErrorHttp) as error:
        dependencia(_request("POST"), _credenciales(rol="paciente"))
    assert error.value.codigo == "ACCESO_DENEGADO"


def test_token_valido_deja_los_claims_en_el_estado_de_la_peticion():
    # Arrange
    request = _request("GET")

    # Act
    dependencia(request, _credenciales(rol="paciente", paciente_id=str(PACIENTE_ID)))

    # Assert
    assert usuario_actual(request)["paciente_id"] == str(PACIENTE_ID)


def test_sin_autenticar_el_usuario_actual_es_none():
    # Act / Assert
    assert usuario_actual(_request("GET")) is None


# ---------------------------------------------------------------------------
# S4 — pertenencia por el claim `paciente_id` (INC-2, opción A)
# ---------------------------------------------------------------------------

PACIENTE_ID = UUID("55555555-5555-4555-8555-555555555555")


@pytest.mark.parametrize("usuario", [None, {"rol": "admin"}, {"rol": "nutricionista"}])
def test_sin_auth_o_con_rol_de_personal_no_hay_paciente_que_restringir(usuario):
    # Act / Assert
    assert paciente_del_token(usuario) is None


def test_paciente_con_claim_valido_devuelve_su_paciente_id():
    # Act
    paciente_id = paciente_del_token({"rol": "paciente", "paciente_id": str(PACIENTE_ID)})

    # Assert
    assert paciente_id == PACIENTE_ID


@pytest.mark.parametrize("claims", [{}, {"paciente_id": ""}, {"paciente_id": "no-es-uuid"},
                                    {"paciente_id": 123}])
def test_paciente_sin_claim_valido_devuelve_403(claims):
    # Act / Assert
    with pytest.raises(ErrorHttp) as error:
        paciente_del_token({"rol": "paciente"} | claims)
    assert error.value.status_code == 403
    assert error.value.codigo == "ACCESO_DENEGADO"


def test_paciente_sobre_un_recurso_ajeno_devuelve_403():
    # Act / Assert
    with pytest.raises(ErrorHttp) as error:
        verificar_pertenencia({"rol": "paciente", "paciente_id": str(PACIENTE_ID)}, uuid4())
    assert error.value.status_code == 403
    assert error.value.codigo == "ACCESO_DENEGADO"


def test_paciente_sobre_su_propio_recurso_pasa_la_verificacion():
    # Act / Assert — no lanza
    verificar_pertenencia({"rol": "paciente", "paciente_id": str(PACIENTE_ID)}, PACIENTE_ID)


def test_admin_sobre_cualquier_recurso_pasa_la_verificacion():
    # Act / Assert — no lanza
    verificar_pertenencia({"rol": "admin"}, uuid4())


@pytest.mark.parametrize("rol", [["admin"], {"nombre": "admin"}, 1, None])
@pytest.mark.parametrize("metodo", ["GET", "POST"])
def test_claim_rol_que_no_es_texto_devuelve_403(rol, metodo):
    # Act / Assert (decisión A, L28: un token firmado con un rol malformado no es un 500)
    with pytest.raises(ErrorHttp) as error:
        dependencia(_request(metodo), _credenciales(rol=rol))
    assert error.value.status_code == 403
    assert error.value.codigo == "ACCESO_DENEGADO"


# ---------------------------------------------------------------------------
# S27 (D2.1) — 401 y 403 con el mensaje fijo del catálogo común
# ---------------------------------------------------------------------------

MENSAJE_401 = "Se requiere un token válido emitido por el API Gateway."
MENSAJE_403 = "No tiene permiso para realizar esta operación."


def _rechazo(accion) -> ErrorHttp:
    with pytest.raises(ErrorHttp) as error:
        accion()
    return error.value


@pytest.mark.parametrize(
    "accion",
    [
        lambda: dependencia(_request("GET"), None),
        lambda: dependencia(
            _request("GET"), _credenciales(exp=datetime.now(timezone.utc) - timedelta(minutes=1))
        ),
        lambda: dependencia(_request("GET"), _credenciales(secreto="otro-secreto-de-al-menos-32-bytes!!")),
    ],
    ids=["sin-token", "expirado", "firma-invalida"],
)
def test_todo_401_usa_el_mensaje_del_catalogo(accion):
    # Act
    error = _rechazo(accion)

    # Assert
    assert (error.status_code, error.codigo, error.detail) == (401, "NO_AUTENTICADO", MENSAJE_401)


@pytest.mark.parametrize(
    "accion",
    [
        lambda: dependencia(_request("POST"), _credenciales(rol="paciente")),
        lambda: dependencia(_request("GET"), _credenciales(rol=["paciente", "admin"])),
        lambda: paciente_del_token({"rol": "paciente"}),
        lambda: paciente_del_token({"rol": "paciente", "paciente_id": "no-es-uuid"}),
        lambda: verificar_pertenencia({"rol": "paciente", "paciente_id": str(PACIENTE_ID)}, uuid4()),
    ],
    ids=["rol-sin-permiso", "varios-roles", "sin-claim", "claim-mal-formado", "recurso-ajeno"],
)
def test_todo_403_usa_el_mensaje_del_catalogo_sin_revelar_el_motivo(accion):
    # Act
    error = _rechazo(accion)

    # Assert
    assert (error.status_code, error.codigo, error.detail) == (403, "ACCESO_DENEGADO", MENSAJE_403)
