import logging
from contextlib import asynccontextmanager
from datetime import time
from importlib.metadata import version

from fastapi import Depends, FastAPI

from catering.infrastructure.config import settings
from catering.infrastructure.correlacion import FiltroDeCorrelacion
from catering.presentation.api.correlacion import CorrelacionDeSolicitud
from catering.presentation.api.documentacion import opciones_de_documentacion
from catering.presentation.api.errores import registrar_manejadores_de_errores
from catering.presentation.api.limites import LimitesDeSolicitud
from catering.presentation.api.security import proteger

# H3: cada línea lleva el id de correlación. El filtro va en los handlers (no en un logger):
# así también lo reciben los registros de librerías que se propagan al raíz.
logging.basicConfig(
	level=settings.log_level,
	format="%(asctime)s %(levelname)s [%(correlation_id)s] %(name)s: %(message)s",
)
for _handler in logging.getLogger().handlers:
	_handler.addFilter(FiltroDeCorrelacion())
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
	logger.info("ms-catering iniciando (env=%s)", settings.app_env)
	# Import diferido: la app (y sus tests) se construyen sin tocar broker ni Consul.
	from catering.infrastructure.persistence.database import AsyncSessionFactory

	procesos = []
	registro = None
	if settings.rabbitmq_url:
		from catering.infrastructure.messaging.consumidor import ConsumidorEventos
		from catering.infrastructure.messaging.manejadores import MANEJADORES
		from catering.infrastructure.messaging.outbox_relay import OutboxRelay
		from catering.infrastructure.reloj import RelojSistema
		from catering.infrastructure.tareas.corte_entregas import TareaCorteEntregas

		procesos = [
			OutboxRelay(
				AsyncSessionFactory,
				settings.rabbitmq_url,
				settings.rabbitmq_exchange,
				settings.outbox_intervalo_segundos,
			),
			ConsumidorEventos(
				AsyncSessionFactory,
				settings.rabbitmq_url,
				settings.rabbitmq_exchange,
				settings.rabbitmq_cola,
				MANEJADORES,
			),
			# Corte D-1 en la víspera, desde la hora de corte de La Paz.
			TareaCorteEntregas(
				AsyncSessionFactory,
				RelojSistema(),
				time.fromisoformat(settings.corte_hora),
				settings.corte_intervalo_segundos,
			),
		]
	if settings.consul_url:
		from catering.infrastructure.discovery.consul import RegistroConsul

		registro = RegistroConsul(
			settings.consul_url,
			settings.servicio_nombre,
			settings.servicio_puerto,
			direccion=settings.servicio_direccion or None,
			reintento_segundos=settings.consul_reregistro_segundos,
		)
	try:
		if registro is not None:
			registro.iniciar()
		for proceso in procesos:
			proceso.iniciar()
		yield
	finally:
		# Aunque el arranque o el servicio salgan por excepción, cada proceso se detiene y la instancia
		# se da de baja en Consul; si uno falla al cerrarse, los demás igual se cierran (S9152).
		# Una cancelación (CancelledError) no se captura: corta los cierres pendientes.
		cierres = [proceso.detener for proceso in procesos]
		if registro is not None:
			cierres.append(registro.desregistrar)
		for cerrar in cierres:
			try:
				await cerrar()
			except Exception:
				logger.exception("Error al cerrar %s", type(cerrar.__self__).__name__)
		logger.info("ms-catering detenido")


app = FastAPI(
	title="ms-catering — NUR-TRICENTER",
	# INC-5: la versión sale de pyproject.toml (única fuente); la etiqueta de la imagen la sigue.
	version=version("ms-catering"),
	lifespan=lifespan,
	# `/calendarios/` responde 404 JSON, no una redirección 307 sin cuerpo (A5).
	redirect_slashes=False,
	# R-10: /docs, /redoc y /openapi.json solo con APP_ENV=development.
	**opciones_de_documentacion(settings.app_env),
)

# ── Exception handlers (D2: cuerpo {codigo, mensaje}) ─────────────────────────

registrar_manejadores_de_errores(app)

# 413 y 415 antes de llegar al endpoint (D2.1).
app.add_middleware(LimitesDeSolicitud, max_bytes=settings.max_tamano_solicitud_bytes)
# H3: registrado el último, es el más externo: toda respuesta lleva `X-Correlation-Id`.
app.add_middleware(CorrelacionDeSolicitud)


# ── Routers ────────────────────────────────────────────────────────────────────

from catering.presentation.api.routers.calendarios import router as calendarios_router  # noqa: E402
from catering.presentation.api.routers.health import router as health_router  # noqa: E402

# Roles (claim `rol` del JWT): el paciente gestiona su calendario; los listados globales,
# crear y cancelar calendarios son de admin (ver dependencias por endpoint en el router).
app.include_router(health_router)
app.include_router(
	calendarios_router,
	dependencies=[
		Depends(
			proteger(
				lectura=("admin", "paciente", "nutricionista"), escritura=("admin", "paciente")
			)
		)
	],
)
