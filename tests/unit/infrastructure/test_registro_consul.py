"""Registro en Consul. Las llamadas HTTP se responden con httpx.MockTransport: no hay red ni Consul real."""
import asyncio
import json
import socket

import httpx

from catering.infrastructure.discovery.consul import RegistroConsul


def _registro(manejador, direccion: str | None = None) -> tuple[RegistroConsul, list[httpx.Request]]:
    recibidas: list[httpx.Request] = []

    def _transport(request: httpx.Request) -> httpx.Response:
        recibidas.append(request)
        return manejador(request)

    registro = RegistroConsul(
        "http://consul:8500/", "ms-catering", 8000,
        transport=httpx.MockTransport(_transport), reintento_segundos=0, direccion=direccion,
    )
    return registro, recibidas


class _AgenteConsul:
    """Agente de Consul en memoria: GET /v1/agent/service/{id} responde 404 si no está registrado."""

    def __init__(self) -> None:
        self.registrados: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/v1/agent/service/register":
            self.registrados.add(json.loads(request.content)["ID"])
            return httpx.Response(200)
        servicio_id = request.url.path.removeprefix("/v1/agent/service/")
        return httpx.Response(200 if servicio_id in self.registrados else 404)


def _registros(recibidas: list[httpx.Request]) -> list[httpx.Request]:
    return [r for r in recibidas if r.method == "PUT" and r.url.path == "/v1/agent/service/register"]


async def _hasta(condicion, limite_segundos: float = 3.0) -> bool:
    fin = asyncio.get_running_loop().time() + limite_segundos
    while asyncio.get_running_loop().time() < fin:
        if condicion():
            return True
        await asyncio.sleep(0.005)
    return condicion()


def test_definicion_anuncia_nombre_puerto_y_health_check_http():
    # Arrange
    registro, _ = _registro(lambda r: httpx.Response(200))

    # Act
    definicion = registro.definicion()

    # Assert
    assert definicion["Name"] == "ms-catering"
    assert definicion["ID"].startswith("ms-catering-")
    assert definicion["Port"] == 8000
    assert definicion["Check"]["HTTP"] == f"http://{definicion['Address']}:8000/health"
    assert definicion["Check"]["DeregisterCriticalServiceAfter"] == "1m"


async def test_registrar_hace_put_al_agente_de_consul_con_la_definicion():
    # Arrange
    registro, recibidas = _registro(_AgenteConsul())

    # Act
    registro.iniciar()
    await registro.esperar_registro()
    await registro.detener()

    # Assert
    assert len(_registros(recibidas)) == 1
    assert _registros(recibidas)[0].url == "http://consul:8500/v1/agent/service/register"


async def test_registrar_reintenta_mientras_consul_no_esta_disponible():
    # Arrange
    agente = _AgenteConsul()
    fallos = iter([httpx.Response(500), httpx.Response(500)])
    registro, recibidas = _registro(lambda r: next(fallos, None) or agente(r))

    # Act
    registro.iniciar()
    await registro.esperar_registro()
    await registro.detener()

    # Assert
    assert len(_registros(recibidas)) == 1


async def test_si_consul_pierde_el_registro_se_vuelve_a_registrar():
    # Arrange: R-1, Consul en modo -dev olvida los registros al reiniciarse.
    agente = _AgenteConsul()
    registro, recibidas = _registro(agente)
    registro.iniciar()
    await registro.esperar_registro()

    # Act
    agente.registrados.clear()

    # Assert
    assert await _hasta(lambda: len(_registros(recibidas)) == 2)
    await registro.detener()


async def test_si_el_registro_sigue_vigente_no_se_vuelve_a_registrar():
    # Arrange
    registro, recibidas = _registro(_AgenteConsul())

    # Act
    registro.iniciar()
    await registro.esperar_registro()
    assert await _hasta(lambda: len(recibidas) >= 10)
    await registro.detener()

    # Assert: comprueba el registro, pero no lo rehace si sigue en el agente.
    assert len(_registros(recibidas)) == 1


async def test_desregistrar_borra_la_instancia_por_su_id():
    # Arrange
    registro, recibidas = _registro(lambda r: httpx.Response(200))

    # Act
    await registro.desregistrar()

    # Assert
    assert recibidas[0].url == (
        f"http://consul:8500/v1/agent/service/deregister/{registro.servicio_id}"
    )


async def test_desregistrar_con_consul_caido_no_lanza_excepcion():
    # Arrange
    def _caido(request):
        raise httpx.ConnectError("sin conexión")

    registro, _ = _registro(_caido)

    # Act / Assert — apagar el servicio no debe fallar por Consul
    await registro.desregistrar()


def test_direccion_inyectada_se_anuncia_y_se_usa_en_el_health_check():
    # Arrange
    registro, _ = _registro(lambda r: httpx.Response(200), direccion="10.0.0.7")

    # Act
    definicion = registro.definicion()

    # Assert: R-19, SERVICIO_DIRECCION manda sobre la resolución del hostname.
    assert definicion["Address"] == "10.0.0.7"
    assert definicion["Check"]["HTTP"] == "http://10.0.0.7:8000/health"


def test_hostname_que_no_resuelve_cae_a_127_0_0_1(monkeypatch):
    # Arrange: R-19, un equipo cuyo hostname no resuelve (p. ej. un .local en macOS).
    def _sin_dns(_hostname):
        raise socket.gaierror(8, "nodename nor servname provided, or not known")

    monkeypatch.setattr(socket, "gethostbyname", _sin_dns)

    # Act
    registro, _ = _registro(lambda r: httpx.Response(200))

    # Assert
    assert registro.definicion()["Address"] == "127.0.0.1"
