# ms-catering — BC4 Gestión de Catering

[![CI](https://github.com/nurtricenter-sistema-mod-6/ms-catering-mod-6/actions/workflows/ci.yml/badge.svg)](https://github.com/nurtricenter-sistema-mod-6/ms-catering-mod-6/actions/workflows/ci.yml)
[![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=nurtricenter-sistema-mod-6_ms-catering-mod-6&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=nurtricenter-sistema-mod-6_ms-catering-mod-6)
[![Coverage](https://sonarcloud.io/api/project_badges/measure?project=nurtricenter-sistema-mod-6_ms-catering-mod-6&metric=coverage)](https://sonarcloud.io/summary/new_code?id=nurtricenter-sistema-mod-6_ms-catering-mod-6)

**Sistema:** NUR-TRICENTER — Sistema Integral de Gestión Nutricional  
**Responsable:** Luis Humberto Navarro Ribeiro  
**Bounded Context:** BC4 – Gestión de Catering (calendario de entrega) · puerto host 8020  
**Diseño del servicio:** [`docs/DESIGN.md`](docs/DESIGN.md) · **Guía de trabajo:** [`CLAUDE.md`](CLAUDE.md)

---

## Descripción

Administra el **calendario de entregas del servicio de catering** por paciente: qué días recibe su
alimentación y en qué dirección, con cualquier cambio sujeto a una anticipación mínima de 2 días.
Además responde a la saga de contratación de ms-contratos, publica el corte D-1 para producción y
repone un día cuando logística registra una incidencia imputable a la empresa.

---

## Lenguaje ubicuo

| Término | Definición |
|---|---|
| **Calendario de Entrega** | Planificación de los días en que el paciente recibirá su alimentación durante el período contratado. |
| **Entrega** | Entrega diaria de paquetes de alimentación programada para un paciente en una dirección específica. |
| **Dirección de Entrega** | Ubicación física donde se entregará el paquete en un día concreto. |
| **Dirección Habitual** | Dirección registrada y nombrada (ej. "trabajo", "domicilio") que el paciente puede reutilizar. |
| **Cambio de Dirección** | Modificación de la dirección de entrega de un día particular. Requiere anticipación mínima de 2 días. |
| **Día de No Entrega** | Día marcado por el paciente en el que no desea recibir su alimentación. |
| **Anticipación Mínima** | Plazo de 2 días requerido para registrar cualquier cambio en el calendario. |
| **Día de reposición** | Entrega agregada al final del período por una incidencia imputable a la empresa. |
| **Corte D-1** | Confirmación, en la víspera, de las entregas de mañana para producción. |
| **Etiqueta** | Identificación del paquete con nombre del paciente, dirección de entrega y número de identificación. |

---

## Historias de usuario cubiertas

| HU | Requisito | Método del dominio |
|----|-----------|-------------------|
| HU-25 | Consultar calendario de entregas | `GET /calendarios/{id}` → query handler |
| HU-26 | Cambiar dirección de un día específico (≥2 días anticipación) | `CalendarioEntrega.cambiar_direccion_entrega()` |
| HU-27 | Marcar un día como sin entrega | `CalendarioEntrega.marcar_dia_sin_entrega()` |
| HU-28 | Validar y rechazar cambios con menos de 2 días de anticipación | `AnticipacionMinima.es_valida()` + `_verificar_anticipacion()` |
| HU-29 | Visualizar calendario consolidado de todos los pacientes (admin) | `GET /calendarios` → query handler |
| HU-30 | Registrar múltiples direcciones habituales y asignarlas al calendario | `CalendarioEntrega.registrar_direccion_habitual()` + `asignar_direccion_habitual_a_dia()` |

El diagrama de clases y las máquinas de estado están en [`docs/DESIGN.md`](docs/DESIGN.md) §5 y §7.

---

## Reglas de negocio e invariantes

- Un calendario cubre 15 o 30 días, con fechas entre 2000-01-01 y 2099-12-31 (I-C1, I-C2), y hay a lo sumo uno
  activo por paciente (I-C3).
- Todo cambio de un día (dirección, sin entrega, dirección habitual) exige **2 días de anticipación** y una
  entrega `PROGRAMADA` de un calendario `ACTIVO`.
- Cancelar el calendario cancela solo las entregas `PROGRAMADA` desde hoy + 2 días; hoy y mañana se entregan.
- La dirección que el paciente no definió es un estado explícito (`direccionPendiente`, D6).
- El «hoy» del negocio es el de La Paz (D7) y lo pone el servidor.

Tabla completa de invariantes, con su código de error y dónde se hacen cumplir:
[`docs/DESIGN.md` §6](docs/DESIGN.md#6-invariantes).

---

## Datos de otros bounded contexts

`ms-catering` es **dueño exclusivo** de los datos de BC4 (Calendario, Entrega, DireccionHabitual,
DiaSinEntrega). Lo que viene de otros servicios llega por eventos y réplicas locales (A4: no hay HTTP
síncrono entre servicios; no hay ningún puerto hacia ms-pacientes).

| Dato | Origen | Cómo llega |
|---|---|---|
| `paciente_id`, `contrato_id`, fechas y duración del calendario | **ms-contratos** (BC3) | Evento `servicio.contratado` |
| `plan_nutricional_id` | **ms-plan-nutricional** (BC2) | Eventos `plan_nutricional.*`; referencia por ID, campo opcional en `CalendarioEntrega` |
| Incidencias de entrega | **ms-logistica** (BC6) | Evento `incidencia_entrega.registrada` |

Los eventos publicados y consumidos están en [`docs/DESIGN.md`](docs/DESIGN.md) §9.

---

## Roles por endpoint (S3, S4)

El rol viaja en el claim `rol` del JWT que emite el API Gateway, y el servicio vuelve a validar el
token. El gateway aplica la misma matriz de roles antes de reenviar. "Propio" significa que, con rol
`paciente`, el calendario debe ser del `paciente_id` del token (si no, 403).

| Método y ruta | Roles |
|---|---|
| `POST /calendarios`, `GET /calendarios`, `GET /calendarios/entregas/fecha/{fecha}`, `DELETE /calendarios/{id}` | admin |
| `GET /calendarios/verificar-modificacion` | admin, nutricionista, paciente |
| `GET /calendarios/paciente/{paciente_id}`, `GET /calendarios/{id}`, `.../entregas`, `.../direcciones` | admin, nutricionista, paciente (propio) |
| `PATCH /calendarios/{id}/entregas/{fecha}/direccion`, `.../sin-entrega`, `.../direccion-habitual` | admin, paciente (propio) |
| `POST /calendarios/{id}/direcciones` | admin, paciente (propio) |
| `GET /health` | público (lo consulta Consul) |

---

## Respuestas y errores (A5, D2, D2.1)

- Todo éxito responde **200 con cuerpo JSON** (nunca 201 ni 204). Crear, cancelar (es lógica), los
  tres `PATCH` de una entrega y registrar una dirección habitual devuelven el calendario completo,
  igual que `GET /calendarios/{id}`.
- Los nombres JSON de HTTP son **camelCase** (`pacienteId`, `fechaInicio`, `direccionInicial`,
  `nuevaDireccion`, `nombreDireccion`, `esPrincipal`, `totalDias`, `direccionesHabituales`…); un
  cuerpo en snake_case se rechaza con 400. El parámetro de query también va en camelCase
  (`/calendarios/verificar-modificacion?fechaEntrega=…`; la fecha de solicitud la pone el servidor
  con su reloj). Los eventos de integración siguen en snake_case (M7).
- `GET /health` es anónimo y responde 200 o 503 con
  `{"estado": "DISPONIBLE"|"NO_DISPONIBLE", "componentes": [{"nombre": "baseDeDatos", "estado": …}, {"nombre": "broker", "estado": …}]}`
  (H2); el componente `broker` aparece solo si `RABBITMQ_URL` está configurado.
- Las colecciones del calendario salen ordenadas: entregas y días sin entrega por fecha, direcciones
  habituales por fecha de creación.

Todo error responde `{"codigo", "mensaje"}` (`presentation/api/errores.py`): 400 para reglas de negocio,
entradas inválidas e ids que no existen (D2), 409 para conflictos de estado, 401/403 para autenticación y
pertenencia, 413/415 para límites del cuerpo, 503 si la base no responde y 500 solo ante un bug. Ninguna entrada
del cliente produce un 500. La tabla completa de códigos, con su excepción y su HTTP, está en
[`docs/DESIGN.md` §13](docs/DESIGN.md#13-catálogo-de-errores); los genéricos son los del catálogo común D2.1
(resumido en `CLAUDE.md`).

---

## Arquitectura — DDD por capas

```
src/catering/
├── domain/                        ← Python puro, sin frameworks
│   ├── model/                     # CalendarioEntrega (AR), Entrega, DireccionHabitual, VOs, enums, eventos, corte D-1
│   ├── exceptions/                # Excepciones de dominio (un código por caso)
│   ├── repositories/              # Puerto CalendarioEntregaRepository (ABC)
│   └── services/                  # ValidadorCambioCalendarioService
├── application/                   ← Orquestación, sin lógica de negocio ni ORM
│   ├── commands/ y queries/       # Dataclasses inmutables
│   ├── use_cases/                 # Una clase por caso de uso
│   └── reloj.py                   # Puerto del reloj (D7)
├── infrastructure/                ← Implementaciones técnicas
│   ├── persistence/               # ORM, repositorio SQLAlchemy, repositorio en memoria, auditoría
│   ├── messaging/                 # Outbox relay, consumidor (inbox, DLQ), manejadores, eventos de integración
│   ├── discovery/                 # Registro en Consul
│   ├── tareas/                    # Job del corte D-1
│   ├── correlacion.py             # Contexto del X-Correlation-Id (H3) y filtro de logging
│   └── config/                    # Settings (pydantic-settings)
└── presentation/api/              # Routers, schemas Pydantic + mappers, errores, seguridad, límites, X-Correlation-Id (H3)
```

---

## Cómo levantarlo

Guía autosuficiente para correr este servicio como repositorio propio (Módulo 6).

**Requisitos.** Docker con Compose v2; para desarrollar, Python 3.12 y uv. La infraestructura común (Consul,
RabbitMQ, el API Gateway y la red externa `nurtricenter_net`) la levanta el repositorio `ms-api-gateway`
(`docker compose up -d --build` allí, o el sistema completo con `scripts/levantar.ps1` del repo `nurtricenter-sistema-mod-6`).

**1. Secretos (`.env`, S6).** Nada se versiona ni tiene valor por defecto: sin `.env` el compose no arranca.
Para el sistema completo, `pwsh -File scripts/generar-env.ps1` del repo `nurtricenter-sistema-mod-6` escribe un `.env` Ãºnico con estas mismas variables. A mano:

```bash
cp .env.example .env
```

| Variable | Origen |
|---|---|
| `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE` | Copiar del `.env` de `ms-api-gateway`: deben ser idénticas en todo el sistema |
| `RABBITMQ_USER`, `RABBITMQ_PASSWORD` | Copiar del `.env` de `ms-api-gateway` (el usuario lo crea RabbitMQ al iniciar su volumen) |
| `CATERING_DB_PASSWORD` | Propia: letras y dígitos, por ejemplo `openssl rand -base64 24 \| tr -dc A-Za-z0-9` |
| `DATABASE_URL`, `APP_ENV`, `LOG_LEVEL` | Solo para correr en el host; `DATABASE_URL` es obligatoria (sin valor por defecto, S6): `postgresql+asyncpg://postgres:<CATERING_DB_PASSWORD>@localhost:5433/db_catering` |

La base fija su contraseña al crear el volumen: si se cambia `CATERING_DB_PASSWORD`, hay que recrear el volumen
(`docker compose down -v`, borra los datos).

**2. Docker.**

```bash
docker compose up -d --build   # catering_db (PostgreSQL 15, host 5433; volumen `catering_postgres_data`) y la API en el host 8020
```

El servicio se registra en Consul como `ms-catering` y se usa por el gateway: `http://localhost:5000/catering/...`
con un token de `POST /auth/login` (claves demo `CLAVE_<ROL>` del `.env` del gateway). El puerto 8020 queda solo
para depurar; también exige token (S2).

**3. En el equipo (desarrollo).**

```bash
docker compose up -d catering_db
uv sync
uv run alembic upgrade head          # el esquema lo crea Alembic
uv run fastapi dev main.py           # http://localhost:8000; lee DATABASE_URL y JWT_SECRET del .env
```

Con la autenticación activada (S2, el valor por defecto) y sin `JWT_SECRET`, la configuración no carga y la API
no arranca. Consul y RabbitMQ quedan desactivados en el host (`CONSUL_URL` y `RABBITMQ_URL` vacíos).

**4. Tests.** No necesitan `.env`: inyectan su propio secreto de prueba.

```bash
uv run pytest tests/unit -q          # unitarias, sin base
uv run pytest -q                     # suite completa: integración contra PostgreSQL migrado (TEST_DATABASE_URL o DATABASE_URL)
```

**5. CI/CD.** El pipeline corre los tests sin secretos y, para desplegar, inyecta como secretos del repositorio
`JWT_SECRET`, `RABBITMQ_USER`, `RABBITMQ_PASSWORD` y `CATERING_DB_PASSWORD` (los mismos nombres del `.env`); `JWT_ISSUER` y
`JWT_AUDIENCE` pueden ser variables comunes.

## Detalles de ejecución

El `docker-compose.yml` necesita la red externa `nurtricenter_net`, que crea el compose del
repositorio ms-api-gateway (Consul, RabbitMQ y gateway). Con esa red levantada y el `.env` completo:

```bash
docker compose up -d
# → API en http://localhost:8020 (sin /docs: APP_ENV=docker, R-10)
```

`depends_on` hace que la API espere a que la base esté sana y a que las migraciones terminen.

| Servicio | Imagen | Puerto (host) | Rol |
|---|---|---|---|
| `catering_db` | postgres:15 | 5433 (`CATERING_DB_PORT`) | Base de datos |
| `catering_migrate` | betonavarro/ms-catering:0.2.1 | — | Aplica `alembic upgrade head` y termina |
| `catering_api` | betonavarro/ms-catering:0.2.1 | 8020 | API FastAPI |

Los nombres llevan el prefijo `catering_` para poder incluir este archivo en el compose del sistema
sin chocar con los demás servicios.

### Imagen publicada

- https://hub.docker.com/r/betonavarro/ms-catering — `betonavarro/ms-catering:0.2.1` es la vigente.
- Para republicarla: `docker build -t betonavarro/ms-catering:0.2.1 .`, `docker login`,
  `docker push betonavarro/ms-catering:0.2.1`.
- La versión sale de `version` en `pyproject.toml` (OpenAPI la anuncia con `importlib.metadata`):
  al publicar una versión nueva se suben juntas esa versión y la etiqueta de la imagen.

> El `Dockerfile` excluye el grupo `test` (`--no-group test`) pero no usa `--no-dev` a propósito:
> `alembic` está en `[dependency-groups] dev` y `catering_migrate` lo necesita dentro de la imagen.
> La imagen corre como el usuario sin privilegios `app` (uid 10001) y fija `python:3.12-slim` por
> digest (el comentario del `Dockerfile` explica cómo actualizarlo). Los `uv sync` usan `--no-build`
> (ninguna dependencia se compila desde sdist) y en runtime se llaman `uvicorn` y `alembic` del
> `.venv` sin `uv run`. No trae `curl`: el healthcheck del compose usa `python -c` con `urllib`.

### Comandos habituales

```bash
docker compose ps                                              # estado y salud
docker compose logs catering_api                               # logs
docker compose exec catering_db psql -U postgres -d db_catering
docker network inspect nurtricenter_net                        # la red del sistema
docker compose down                                            # detener (con -v borra también los datos)
```

La prueba de punta a punta del sistema y la colección Postman `NUR-TRICENTER-Defensa` viven en el
repositorio ms-api-gateway.

### Migraciones (Alembic)

Los modelos ORM (`infrastructure/persistence/orm_models.py`) son la **fuente de la verdad** del esquema.

```bash
uv run alembic upgrade head                                  # aplicar migraciones
uv run alembic revision --autogenerate -m "cambio"           # generar migración tras cambiar un modelo ORM
uv run alembic downgrade -1                                  # revertir la última migración
uv run alembic history                                       # ver historial
```

> **Respaldo manual:** `bd-ms-catering.sql` recrea la BD sin Alembic contra un Postgres vacío:
> `docker compose exec -T catering_db psql -U postgres -d db_catering < bd-ms-catering.sql`.
> No combines ambos métodos sobre la misma BD.

---

## Calidad de código

**Extensiones recomendadas** (VS Code las sugiere al abrir el repositorio, `.vscode/extensions.json`):
SonarQube for IDE (`sonarsource.sonarlint-vscode`), Python (`ms-python.python`), Ruff
(`charliermarsh.ruff`) y EditorConfig (`editorconfig.editorconfig`). El editor formatea al guardar
con ruff. En PyCharm se instala el plugin *SonarQube for IDE* desde el marketplace.

**Regla de tabs:** el código Python se indenta con tabs, no con espacios. La fija ruff
(`[tool.ruff.format] indent-style = "tab"` en `pyproject.toml`) y la aplica el editor por
`.editorconfig`. JSON, YAML y TOML usan 2 espacios. `.gitattributes` fuerza finales de línea LF.

```bash
npm install                                          # una vez: instala husky y activa los hooks
uv run ruff check --fix . && uv run ruff format .    # formatear y corregir lo automático
uv run ruff format --check . && uv run ruff check .  # chequeo (exit 1 si hay espacios o errores)
```

### Hooks de git (husky)

Después de clonar, `npm install` instala husky, lint-staged y commitlint y activa los hooks.

| Hook | Corre | Bloquea si… |
|---|---|---|
| `pre-commit` | `npx lint-staged`: `ruff check --fix` y `ruff format` sobre los `.py` del stage | queda un error que ruff no arregla solo. Lo arreglado vuelve al stage |
| `commit-msg` | `commitlint` (`@commitlint/config-conventional`) | el mensaje no es `tipo(alcance): resumen` |
| `pre-push` | `ruff format --check`, `ruff check` y `pytest tests/unit` | hay un archivo sin formato, un error de lint o un test unitario roto |

Integración y contrato no corren en el `pre-push` porque necesitan PostgreSQL: los corre el CI.
No se saltan los hooks con `--no-verify`.

### CI (GitHub Actions)

`.github/workflows/ci.yml` corre en cada push a `main`, `develop` y `feature/**`, y en cada PR hacia
`main` o `develop`. Un job `build` sobre `ubuntu-latest` con un PostgreSQL 15 de servicio:

1. `uv sync --frozen`.
2. `ruff format --check` y `ruff check`.
3. `alembic upgrade head` sobre la base del job.
4. Cobertura oficial: `pytest tests/unit --cov` (falla bajo el 80 %).
5. Suite completa (unit + integración + contrato) con `coverage.xml`. Falla si alguna prueba se
   omite, porque en el CI la base siempre está.
6. Análisis de SonarCloud con la cobertura (solo si existe el secret `SONAR_TOKEN`).

| Tipo (Settings → Secrets and variables → Actions) | Nombre | Valor |
|---|---|---|
| Secret | `SONAR_TOKEN` | token de SonarCloud (My Account → Security) |
| Variable | `SONAR_ORGANIZATION` | organization key de SonarCloud |
| Variable | `SONAR_PROJECT_KEY` | project key de SonarCloud |

En SonarCloud el *Automatic Analysis* debe estar apagado: si no, rechaza el análisis del CI.
La configuración del análisis está en `sonar-project.properties`: `sonar.sources=src,Dockerfile`
(el `Dockerfile` está fuera de `src` y, sin nombrarlo, Sonar no lo analizaría) y `sonar.tests=tests`
(los tests no cuentan como código fuente, pero las reglas de test se les siguen aplicando).

**Cobertura en local** (el mismo XML que lee Sonar; sin BD, integración y contrato se omiten):

```bash
uv run pytest --cov --cov-report=xml:coverage.xml
```

### Revisión de PR (CodeRabbit)

CodeRabbit revisa cada PR hacia `main` y `develop` (no los drafts) y comenta en español. Su
configuración está en `.coderabbit.yaml`:

- Toma como guía `CLAUDE.md`, las skills de `.claude/` y `docs/DESIGN.md`, y tiene instrucciones
  por capa (domain, application, infrastructure, presentation, migraciones y tests) con las reglas
  del sistema.
- Corre ruff (con `pyproject.toml`), hadolint, gitleaks, yamllint y actionlint.
- Excluye archivos generados: `uv.lock`, `package-lock.json`, `htmlcov*/`, `coverage*.xml`, `pacts/*.json`.
- Requiere la GitHub App de CodeRabbit instalada en la organización. Para pedir una revisión a
  mano: comentar `@coderabbitai review` en el PR.

---

## Pruebas y cobertura

Pruebas unitarias (`tests/unit/`), de integración (`tests/integration/`) y de contrato con Pact
(`tests/contract/`).

```bash
uv sync                                   # instala dev + test
uv run pytest tests/unit -q               # unitarias (no necesitan PostgreSQL)
docker compose up -d catering_db && uv run alembic upgrade head
uv run pytest -m integration -v           # integración (BD migrada)
uv run pytest -m contract -v              # contratos Pact

# COBERTURA OFICIAL — capa unitaria (umbral: 80 %)
uv run pytest tests/unit --cov --cov-report=term-missing --cov-report=html:htmlcov-unit --cov-report=xml:coverage-unit.xml
# Cobertura de la suite completa (requiere PostgreSQL)
uv run pytest --cov --cov-report=term-missing --cov-report=html:htmlcov
```

| Alcance | Detalle |
|---|---|
| Unitarias | Dominio, casos de uso con `AsyncMock(spec=...)` del puerto, presentación sin I/O (mapper, tabla excepción→HTTP, seguridad, límites, composición) e infraestructura sin I/O (consumidor, manejadores, outbox, Consul, reloj, repositorio en memoria, mapeo dominio↔ORM) |
| Integración | `httpx.AsyncClient` contra la app real y PostgreSQL, **sin mocks** y sin dejar filas; incluye el guardián del entorno |
| Contratos (Pact) | Consumidor simulado `app-paciente` → ms-catering, verificación del provider y guardián estático |
| Cobertura oficial | ≥ 80 % sobre `tests/unit` (`fail_under = 80`); `htmlcov-unit/` y `coverage-unit.xml` no se versionan |

`.claude/` incluye tres subagentes (`test-writer`, `integration-test-writer`, `pact-writer`) y tres
skills de testing con alcances que no se solapan; los guardianes
(`tests/integration/test_convenciones_del_entorno.py` y `tests/contract/test_convenciones_contrato.py`)
comprueban sus reglas en cada corrida. Detalle en **[tests/README.md](tests/README.md)**.
