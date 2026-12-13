# ms-catering — BC4 Gestión de Catering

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

| Regla | Implementación |
|---|---|
| **I-C1**: un calendario cubre **15 o 30 días** | `crear()` / `crear_para_contrato()` → `DuracionInvalidaError` |
| **I-C2**: `fecha_fin >= fecha_inicio` y fechas entre 2000-01-01 y 2099-12-31 | `FechasInvalidasError` / `FechaFueraDelRangoAdmitidoError` (400), nunca un desborde |
| **I-C3**: a lo sumo un calendario activo por paciente | El dominio lo comprueba (`CalendarioSolapadoError`) y el índice único parcial `uq_calendarios_paciente_activo` lo garantiza en la base |
| **I-C4**: a lo sumo una dirección habitual principal | `registrar_direccion_habitual(..., es_principal=True)` desmarca la anterior |
| Cualquier cambio requiere ≥ 2 días de anticipación | `AnticipacionMinima.es_valida()` → `AnticipacionInsuficienteError` |
| Solo se modifican entregas `PROGRAMADA` | `Entrega.es_modificable` → `EntregaNoModificableError` |
| No se modifica un calendario inactivo | `_verificar_activo()` → `CalendarioInactivoError` |
| La fecha del cambio está dentro del período | `_verificar_rango()` → `FechaFueraDeRangoError` |
| Nombres de dirección habitual únicos (comparación exacta) | `registrar_direccion_habitual()` → `DireccionHabitualDuplicadaError` |
| La dirección que el paciente no definió es un estado (D6) | `DireccionEntrega.pendiente`; el GET la devuelve como `direccionPendiente` |
| Cancelar el calendario cancela las entregas `PROGRAMADA` desde hoy + 2 días | `cancelar_calendario(fecha_solicitud)` en cascada (respeta `SIN_ENTREGA` y `ENTREGADA`); hoy y mañana se entregan igual y el corte D-1 las incluye |
| El día de reposición se publica (D5) | `agregar_dia_reposicion()` emite `DiaReposicionAgregado` → `dia_reposicion.agregado` |
| Un contrato anulado descarta su calendario | `descartar()`: estado `DESCARTADO`, idempotente, sin evento; si la anulación llega antes que la contratación queda en `contratos_anulados` y la contratación se rechaza con `CONTRATO_ANULADO` |
| "Hoy" del negocio en America/La_Paz (D7) | Puerto `Reloj` (`application/reloj.py`); nunca `date.today()` en la lógica |
| Corte D-1 de las entregas de mañana | `ConfirmarEntregasDelDiaUseCase` + job `TareaCorteEntregas` → `entregas_del_dia.confirmadas`; antes de la hora de corte recupera el corte de hoy si se perdió |
| Fechas de auditoría (D8) | `fecha_creacion` / `fecha_modificacion` las fija `infrastructure/persistence/auditoria.py`; un cambio en una fila hija (también en su `DireccionEntrega`) mueve la fecha del calendario |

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
  cuerpo en snake_case se rechaza con 400. Los parámetros de ruta y de query no cambian
  (`/calendarios/verificar-modificacion?fecha_entrega=…`; la fecha de solicitud la pone el servidor
  con su reloj). Los eventos de integración siguen en snake_case (M7).
- `GET /health` es anónimo y responde 200 o 503 con
  `{"estado": "DISPONIBLE"|"NO_DISPONIBLE", "componentes": [{"nombre": "baseDeDatos", "estado": …}, {"nombre": "broker", "estado": …}]}`
  (H2); el componente `broker` aparece solo si `RABBITMQ_URL` está configurado.
- Las colecciones del calendario salen ordenadas: entregas y días sin entrega por fecha, direcciones
  habituales por fecha de creación.

Todo error responde `{"codigo", "mensaje"}` (`presentation/api/errores.py`). Ninguna entrada del
cliente produce un 500.

| Excepción / caso | HTTP | `codigo` |
|---|---|---|
| `AnticipacionInsuficienteError` | 400 | `ANTICIPACION_INSUFICIENTE` |
| `FechaFueraDeRangoError` (fecha fuera del calendario) | 400 | `FECHA_FUERA_DE_RANGO` |
| `DuracionInvalidaError` (I-C1) | 400 | `DURACION_INVALIDA` |
| `FechasInvalidasError` (I-C2: fin anterior al inicio) | 400 | `FECHAS_INVALIDAS` |
| `FechaFueraDelRangoAdmitidoError` (I-C2: fuera de 2000-01-01..2099-12-31) | 400 | `FECHA_FUERA_DEL_RANGO_ADMITIDO` |
| `FechaInicioIlegibleError` (solo en `calendario.rechazado`) | 400 | `FECHA_INICIO_ILEGIBLE` |
| `IdInvalidoError` (paciente o plan vacío) · UUID mal formado en la ruta o la query | 400 | `ID_INVALIDO` |
| `CalendarioNoEncontradoError` · `EntregaNoEncontradaError` · `DireccionHabitualNoEncontradaError` (D2: un id que no existe es 400) | 400 | `CALENDARIO_NO_ENCONTRADO` · `ENTREGA_NO_ENCONTRADA` · `DIRECCION_HABITUAL_NO_ENCONTRADA` |
| `PacienteSinCalendarioActivoError` (`GET /calendarios/paciente/{id}`) | 400 | `PACIENTE_SIN_CALENDARIO_ACTIVO` |
| Cuerpo o parámetro inválido (el mensaje nombra el campo en camelCase) | 400 | `SOLICITUD_INVALIDA` |
| `ValueError` de un objeto de valor (p. ej. dirección vacía) | 400 | `VALOR_INVALIDO` |
| Valor que la base rechaza (texto más largo que la columna, carácter NUL) | 400 | `DATO_FUERA_DE_RANGO` |
| Sin token / token inválido o vencido | 401 | `NO_AUTENTICADO` |
| Rol insuficiente · varios `rol` · paciente sin claim `paciente_id` · calendario ajeno | 403 | `ACCESO_DENEGADO` |
| Path inexistente (también con barra final) / método no permitido | 404 / 405 | `RECURSO_NO_ENCONTRADO` / `METODO_NO_PERMITIDO` |
| `EntregaNoModificableError` | 409 | `ENTREGA_NO_MODIFICABLE` |
| `CalendarioInactivoError` | 409 | `CALENDARIO_INACTIVO` |
| `DireccionHabitualDuplicadaError` (también la violación de `uq_direcciones_calendario_nombre`) | 409 | `DIRECCION_HABITUAL_DUPLICADA` |
| `CalendarioSolapadoError` (I-C3, también la violación de `uq_calendarios_paciente_activo`) | 409 | `CALENDARIO_SOLAPADO` |
| Otra violación de integridad en la base | 409 | `CONFLICTO_DE_DATOS` |
| Cuerpo mayor que 1 MiB (`MAX_TAMANO_SOLICITUD_BYTES`) / cuerpo que no es JSON | 413 / 415 | `SOLICITUD_DEMASIADO_GRANDE` / `TIPO_DE_CONTENIDO_NO_SOPORTADO` |
| Base de datos inalcanzable | 503 | `SERVICIO_NO_DISPONIBLE` |
| Bug real del servidor | 500 | `ERROR_INTERNO` (mensaje fijo) |

Los códigos y mensajes genéricos son los del catálogo común D2.1 (resumido en `CLAUDE.md`),
implementados en `presentation/api/errores_genericos.py`. No hay concurrencia optimista (ninguna
columna de versión), así que `CONFLICTO_DE_CONCURRENCIA` no aplica.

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

Guía autosuficiente: sirve igual en el monorepo y con este servicio como repositorio propio (Módulo 6).

**Requisitos.** Docker con Compose v2; para desarrollar, Python 3.12 y uv. La infraestructura común (Consul,
RabbitMQ, el API Gateway y la red externa `nurtricenter_net`) la levanta el repositorio `ms-api-gateway`
(`docker compose up -d --build` allí, o el sistema completo con `scripts/levantar.ps1`).

**1. Secretos (`.env`, S6).** Nada se versiona ni tiene valor por defecto: sin `.env` el compose no arranca.
En el monorepo, `pwsh -File ms-api-gateway/scripts/generar-env.ps1` lo escribe. A mano:

```bash
cp .env.example .env
```

| Variable | Origen |
|---|---|
| `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE` | Copiar del `.env` de `ms-api-gateway`: deben ser idénticas en todo el sistema |
| `RABBITMQ_USER`, `RABBITMQ_PASSWORD` | Copiar del `.env` de `ms-api-gateway` (el usuario lo crea RabbitMQ al iniciar su volumen) |
| `CATERING_DB_PASSWORD` | Propia: letras y dígitos, por ejemplo `openssl rand -base64 24 \| tr -dc A-Za-z0-9` |
| `DATABASE_URL`, `APP_ENV`, `LOG_LEVEL` | Solo para correr en el host: `postgresql+asyncpg://postgres:<CATERING_DB_PASSWORD>@localhost:5433/db_catering` |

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
| `catering_migrate` | betonavarro/ms-catering:0.2.0 | — | Aplica `alembic upgrade head` y termina |
| `catering_api` | betonavarro/ms-catering:0.2.0 | 8020 | API FastAPI |

Los nombres llevan el prefijo `catering_` para poder incluir este archivo en el compose del sistema
sin chocar con los demás servicios.

### Imagen publicada

- https://hub.docker.com/r/betonavarro/ms-catering — `betonavarro/ms-catering:0.2.0` es la vigente.
- Para republicarla: `docker build -t betonavarro/ms-catering:0.2.0 .`, `docker login`,
  `docker push betonavarro/ms-catering:0.2.0`.

> El `Dockerfile` excluye el grupo `test` (`--no-group test`) pero no usa `--no-dev` a propósito:
> `alembic` está en `[dependency-groups] dev` y `catering_migrate` lo necesita dentro de la imagen.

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
