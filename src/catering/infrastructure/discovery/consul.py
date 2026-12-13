"""Registro del microservicio en Consul (Service Discovery).

Al arrancar, la instancia se anuncia con su IP y puerto, más un health check HTTP a /health.
El api-gateway pregunta a Consul por las instancias sanas y reparte las peticiones entre ellas.

R-1: Consul corre en modo -dev (en memoria) y pierde los registros al reiniciarse. Mientras la
instancia vive, cada `reintento_segundos` comprueba que su registro siga en el agente y, si no
está, lo vuelve a crear. No se re-registra a ciegas para no reiniciar el estado del health check.
"""
import asyncio
import logging
import socket

import httpx

logger = logging.getLogger(__name__)


def _direccion_propia(hostname: str) -> str:
    """IP del contenedor en la red de Docker: la que el gateway y el health check alcanzan.

    R-19: si el hostname no resuelve (un `.local` de macOS fuera de Docker), cae a 127.0.0.1
    en lugar de impedir el arranque. Con `SERVICIO_DIRECCION` no se resuelve nada.
    """
    try:
        return socket.gethostbyname(hostname)
    except OSError as error:
        logger.warning("No se pudo resolver el hostname %s (%s); se anuncia 127.0.0.1", hostname, error)
        return "127.0.0.1"


class RegistroConsul:
    def __init__(
        self,
        consul_url: str,
        nombre: str,
        puerto: int,
        transport: httpx.AsyncBaseTransport | None = None,
        reintento_segundos: float = 10.0,
        direccion: str | None = None,
    ) -> None:
        self._consul_url = consul_url.rstrip("/")
        self._nombre = nombre
        self._puerto = puerto
        self._transport = transport
        self._reintento = reintento_segundos
        hostname = socket.gethostname()
        self._direccion = direccion or _direccion_propia(hostname)
        self.servicio_id = f"{nombre}-{hostname}"
        self._tarea: asyncio.Task | None = None
        self._registrado = asyncio.Event()

    def definicion(self) -> dict:
        return {
            "ID": self.servicio_id,
            "Name": self._nombre,
            "Address": self._direccion,
            "Port": self._puerto,
            "Tags": ["nurtricenter", "python", "fastapi"],
            "Check": {
                "HTTP": f"http://{self._direccion}:{self._puerto}/health",
                # R-12: con 5 s (y 3 s de espera) una caída sale del balanceo del gateway en <= 8 s.
                "Interval": "5s",
                "Timeout": "3s",
                "DeregisterCriticalServiceAfter": "1m",
            },
        }

    def _cliente(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=5, transport=self._transport)

    def iniciar(self) -> None:
        self._tarea = asyncio.create_task(self._mantener_registro(), name="registro-consul")

    async def esperar_registro(self) -> None:
        """Espera el primer registro (la tarea sigue comprobándolo después)."""
        if self._tarea is not None:
            await self._registrado.wait()

    async def detener(self) -> None:
        if self._tarea is not None and not self._tarea.done():
            self._tarea.cancel()
            try:
                await self._tarea
            except asyncio.CancelledError:
                pass

    async def _esta_registrado(self, client: httpx.AsyncClient) -> bool:
        respuesta = await client.get(f"{self._consul_url}/v1/agent/service/{self.servicio_id}")
        if respuesta.status_code == 404:
            return False
        respuesta.raise_for_status()
        return True

    async def _mantener_registro(self) -> None:
        # Consul puede tardar en estar listo o reiniciarse: se comprueba sin bloquear la API.
        consul_disponible: bool | None = None  # para loguear solo los cambios de estado
        while True:
            try:
                async with self._cliente() as client:
                    if not await self._esta_registrado(client):
                        respuesta = await client.put(
                            f"{self._consul_url}/v1/agent/service/register", json=self.definicion()
                        )
                        respuesta.raise_for_status()
                        logger.info(
                            "%s en Consul como %s (%s:%d)",
                            "Re-registrado" if self._registrado.is_set() else "Registrado",
                            self.servicio_id, self._direccion, self._puerto,
                        )
                        self._registrado.set()
                consul_disponible = True
            except httpx.HTTPError as error:
                if consul_disponible is not False:
                    logger.warning("Consul no disponible (%s); reintento cada %.0f s", error, self._reintento)
                consul_disponible = False
            await asyncio.sleep(self._reintento)

    async def desregistrar(self) -> None:
        # Primero se detiene el mantenimiento, para que no vuelva a registrar tras la baja.
        await self.detener()
        try:
            async with self._cliente() as client:
                await client.put(
                    f"{self._consul_url}/v1/agent/service/deregister/{self.servicio_id}"
                )
            logger.info("Desregistrado de Consul: %s", self.servicio_id)
        except httpx.HTTPError as error:
            logger.warning("No se pudo desregistrar de Consul: %s", error)
