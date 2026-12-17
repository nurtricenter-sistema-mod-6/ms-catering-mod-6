# CLAUDE.md — ms-catering

Guía de trabajo de este repositorio. Es autosuficiente: contiene las reglas comunes del sistema
NUR-TRICENTER que aplican a este servicio. El detalle interno del servicio está en `docs/DESIGN.md`.

## Qué es esto

`ms-catering` es el microservicio del **BC4 — Catering (calendario de entrega)** del sistema
NUR-TRICENTER: administra el calendario de entregas de cada paciente, responde a la saga de
contratación de ms-contratos, publica el corte D-1 para producción y repone días por incidencias de
logística.

| Dato | Valor |
|---|---|
| Stack | Python >= 3.12, FastAPI, SQLAlchemy async + asyncpg, PostgreSQL 15, Alembic, aio-pika, gestionado con **uv** (no pip, no poetry) |
| Puertos | 8020 en el host, 8000 en el contenedor |
| Nombre en Consul (H1) | `ms-catering` (`SERVICIO_NOMBRE`) |
| Ruta del gateway | `/catering/**` (el gateway quita el prefijo) |
| Cola RabbitMQ | `ms-catering.eventos` en el exchange `nurtricenter.events`; DLQ `ms-catering.eventos.dlq` |

Numeración de los BC del sistema (K1): BC1 pacientes y evaluación, BC2 plan nutricional, BC3
contratos y facturación, BC4 catering, BC5 producción, BC6 logística.

La documentación y los nombres de test están en español. Mantené ese idioma.

## Comandos

```bash
uv sync                                              # instalar (grupos dev + test)

docker compose up -d catering_db                     # solo la BD (puerto 5433)
uv run alembic upgrade head                          # el esquema lo crea Alembic (en Docker, `catering_migrate`)
uv run fastapi dev main.py                           # API en el host → :8000, docs en /docs (solo APP_ENV=development, R-10)
docker compose up -d                                 # stack completo (API en 8020)

uv run pytest tests/unit -q                          # unitarias (no necesitan BD)
uv run pytest -m integration -v                      # integración (necesita BD migrada)
uv run pytest -m contract -v                         # contratos Pact
uv run pytest -q                                     # suite completa

# Cobertura OFICIAL (>= 80 %): capa unitaria, sin BD
uv run pytest tests/unit --cov --cov-report=term-missing \
    --cov-report=html:htmlcov-unit --cov-report=xml:coverage-unit.xml

uv run pytest --cov --cov-report=xml:coverage.xml   # coverage.xml que lee SonarCloud (el CI lo genera con BD)

npm install                                          # instala husky, lint-staged y commitlint y activa los hooks de git (una vez)
uv run ruff check --fix . && uv run ruff format .    # formatear (en este orden: --fix reordena imports)
uv run ruff format --check . && uv run ruff check .  # chequeo de todo el repo; lo corren el pre-push y el CI
```

## Calidad de código

- **Indentación con tabs en el código Python**: la fija `[tool.ruff.format] indent-style = "tab"` y la exige `ruff format --check` (sale con 1 si un archivo tiene espacios). `.editorconfig` la aplica en el editor; JSON, YAML y TOML van con 2 espacios (YAML no admite tabs).
- **Linter**: ruff con `E`, `F`, `W`, `I` (`pyproject.toml`). Se ignoran `W191`, `E111`, `E114`, `E117` (chocan con los tabs) y `E501`. Los ejemplos de código dentro de un docstring también van con tabs, o salta `E101`.
- **Los `.md` quedan fuera de ruff** (`extend-exclude`): ruff formatearía los bloques de código de la documentación y de las skills.
- **Hooks de git** (husky; `npm install` los activa con `core.hooksPath = .husky/_`):
  - `pre-commit`: `npx lint-staged` corre `ruff check --fix` y `ruff format` sobre los `.py` del stage (`.lintstagedrc.mjs`) y vuelve a stagear lo corregido.
  - `commit-msg`: commitlint con `@commitlint/config-conventional` (`commitlint.config.mjs`; `subject-case` desactivado).
  - `pre-push`: `ruff format --check`, `ruff check` y `pytest tests/unit`.
  - **Nunca `--no-verify`.** Si un hook falla, se corrige la causa.
- **CI** (`.github/workflows/ci.yml`): push a `main`, `develop`, `feature/**` y PR hacia `main`/`develop`. Postgres 15 de servicio, ruff, `alembic upgrade head`, cobertura oficial de `tests/unit`, suite completa con `coverage.xml` (falla si alguna prueba se omite) y SonarCloud (`sonarqube-scan-action`, solo con `SONAR_TOKEN`). Usa el secret `SONAR_TOKEN` y las variables `SONAR_ORGANIZATION` y `SONAR_PROJECT_KEY`; el resto de `sonar.*` vive en `sonar-project.properties`. `relative_files = true` en `[tool.coverage.run]` hace que Sonar resuelva las rutas de `coverage.xml`.
- **CodeRabbit** (`.coderabbit.yaml`, schema v2): revisa los PR hacia `main` y `develop` en `es-AR`, con instrucciones por capa que citan estas reglas, más ruff, hadolint, gitleaks, yamllint y actionlint. Si cambiás una regla de esta guía que esas instrucciones citan, actualizalas en el mismo cambio.
- `.gitattributes` fuerza finales LF; `.vscode/` recomienda SonarQube for IDE, Python, Ruff y EditorConfig, y formatea al guardar con ruff.

## Trampas del entorno

- **La BD escucha en el 5433.** Si Windows lo tiene reservado (Hyper-V): `CATERING_DB_PORT=55433` para el compose y `DATABASE_URL` / `TEST_DATABASE_URL` apuntando a ese puerto.
- **BD levantada pero sin migrar** → las pruebas de integración se omiten (skip); corré `uv run alembic upgrade head`.
- **Cobertura en 0 %** → falta la instalación editable: `uv sync`.
- **`concurrency = ["greenlet", "thread"]`** en `[tool.coverage.run]` es obligatorio: sin él, las líneas tras cada `await session.execute()` no se trazan.
- **`fail_under = 80` aplica a cualquier invocación con `--cov`**; la medición oficial es `tests/unit` completo.
- **Imagen vigente: `betonavarro/ms-catering:0.2.1`**, construida por el compose (`build: .`). Si cambiás `src/`, `docker compose up -d --build`. El `Dockerfile` excluye el grupo `test`, corre como el usuario `app` (uid 10001, no root), sincroniza con `--no-build`, arranca `uvicorn`/`alembic` del `.venv` sin `uv run`, no trae `curl` (healthcheck con `python -c`) y fija la base por digest. La versión tiene una sola fuente: `version` de `pyproject.toml` (OpenAPI la lee con `importlib.metadata`; un test lo vigila); la etiqueta de la imagen la sigue: cambiar la imagen y republicarla exige subir las dos.
- **El compose necesita la red externa `nurtricenter_net`**, que crea el compose del repositorio ms-api-gateway (Consul + RabbitMQ + gateway). En el host, Consul y RabbitMQ quedan **desactivados** por defecto (`CONSUL_URL`, `RABBITMQ_URL` vacíos). La autenticación está **activada** por defecto (S2): apagarla exige `AUTH_HABILITADA=false` explícito y solo en desarrollo.
- **Cola sin DLX**: si `ms-catering.eventos` ya existía sin argumentos de dead letter, RabbitMQ responde `PRECONDITION_FAILED`; en desarrollo se borra una vez.
- **FastAPI 0.13x** no expone las rutas de un router incluido en `app.routes`: usá `app.openapi()["paths"]` o `calendarios.router.routes`.

## Arquitectura

Clean Architecture + DDD + CQRS ligero. Dependencias hacia adentro: `presentation → application → domain`, con `infrastructure` implementando los puertos. El dominio es Python puro.

```
src/catering/
├── domain/          model/ (AR CalendarioEntrega + Entrega, DireccionHabitual, VOs, enums, eventos, corte), exceptions/, repositories/ (puerto ABC), services/
├── application/     commands/ y queries/ (dataclasses frozen), use_cases/ (una clase por caso de uso), reloj.py (puerto)
├── infrastructure/  persistence/ (ORM, repo SQLAlchemy, repo en memoria, auditoría), messaging/ (outbox, consumidor, manejadores), discovery/ (Consul), tareas/ (corte D-1), config/
└── presentation/    api/routers/, api/schemas/ (Pydantic + mapper), errores.py, security.py, limites.py, correlacion.py (H3), main.py
```

- **Caso de uso canónico:** `obtener_por_id` → si `None`, `CalendarioNoEncontradoError` → método de dominio → `guardar`.
- **El agregado se carga y se guarda completo.** Las colecciones de `CalendarioEntregaORM` son `lazy="raise"`; toda lectura pasa por `_EAGER` (`selectinload`). Nunca uses `session.get()` para el agregado.
- **El repositorio escribe el outbox en la misma sesión** que el agregado (M4).
- **Inyección:** `_get_repo` del router tipa el **puerto** (`CalendarioEntregaRepository`), no la implementación — un test lo vigila. Usa `Depends(get_db_session, scope="function")`: el commit ocurre **antes** de la respuesta, así un fallo de la base nunca llega al cliente como 200.
- **Seguridad:** `proteger` deja los claims en `request.state.usuario`. Con rol `paciente`, sin claim `paciente_id` → 403 y un calendario ajeno → 403; admin y nutricionista no tienen restricción de pertenencia.
- **Saga y corte D-1:** `servicio.contratado` responde `calendario.creado` (con `contrato_id`) o `calendario.rechazado`; `contrato.anulado` deja el calendario `DESCARTADO` (si llega antes que la contratación, queda en `contratos_anulados` y la contratación se rechaza con `CONTRATO_ANULADO`; sobre un calendario ya cerrado no hace nada). `TareaCorteEntregas` publica `entregas_del_dia.confirmadas` en la víspera desde `CORTE_HORA` (La Paz) y, antes de esa hora, recupera el corte de hoy si se perdió. En el consumidor, solo el choque con `eventos_procesados_pkey` es "ya procesado"; otra `IntegrityError` es transitoria.
- **Dirección pendiente (D6):** la dirección que el paciente nunca definió es `DireccionEntrega.pendiente` y viaja como `direccion_pendiente`.

Eventos publicados y consumidos, endpoints, errores, persistencia y decisiones: `docs/DESIGN.md`.

## Invariantes de negocio que conviene saber de memoria

- **Anticipación mínima: 2 días** (`fecha_entrega - fecha_solicitud >= 2`). La fecha de solicitud es `Reloj.hoy_negocio()` (La Paz), inyectada en el router por `_get_reloj`; el cliente no la manda.
- **Creación:** 15 o 30 días (I-C1), `fecha_fin >= fecha_inicio` y fechas entre 2000-01-01 y 2099-12-31 (I-C2), y un solo calendario activo por paciente (I-C3, también índice único parcial en la base).
- Una sola dirección habitual principal (I-C4): registrar otra principal desmarca la anterior.
- Orden de las guardas al modificar un día: calendario ACTIVO → fecha en rango → anticipación → entrega existe → entrega PROGRAMADA.
- Solo una entrega `PROGRAMADA` es modificable; `cancelar_calendario(fecha_solicitud)` cancela en cascada solo las `PROGRAMADA` desde hoy + 2 días (R-5). Hoy y mañana siguen `PROGRAMADA` y el corte D-1 las incluye aunque el calendario esté `CANCELADO`.
- `PAUSADO` no tiene método de dominio: solo llega por rehidratación.
- Nombres de dirección habitual: comparación **exacta** (distingue mayúsculas).
- `crear()` genera una entrega por día y valida I-C1..I-C3; el constructor (rehidratación) no valida. Es deliberado: `construir_calendario` lo usa para rangos cortos en los tests.

## Reglas comunes del sistema

Reglas que comparten los seis microservicios y el gateway. **DEBE** = obligatoria. El catálogo de
eventos de integración del sistema manda sobre los contratos de los eventos: un contrato se cambia
en este orden: catálogo, productor, consumidores (G2).

**Gobierno (G).**
- **G1**: lo transversal tiene una sola fuente de verdad (estas reglas y el catálogo de eventos); `docs/DESIGN.md` y el README describen el interior y no pueden contradecirla.
- **G3**: el código es la verdad cuando un documento lo contradice; se corrige uno de los dos, nunca quedan distintos.

**Arquitectura (A).**
- **A1**: dependencias hacia adentro; el dominio no importa ORM, web, broker ni serialización.
- **A2**: Application no usa el ORM (SQLAlchemy).
- **A3**: eventos de dominio y de integración separados; la traducción ocurre en el borde (`eventos_integracion.py`), nunca en el agregado.
- **A4**: no hay HTTP síncrono entre servicios en tiempo de ejecución. Los clientes HTTP que solo usan los tests Pact están permitidos.
- **A5**: todo éxito es **200 con cuerpo JSON** (nunca 201 ni 204); una creación o un comando devuelven el recurso como lo devuelve su GET. Nombres JSON en HTTP en **camelCase**; toda respuesta es JSON, incluidos errores y `/health`.

**DDD (D).**
- **D1**: las invariantes se comprueban dentro del agregado antes de mutar el estado, citando su código (`# I-C3`).
- **D2**: todo fallo de negocio esperable responde 400 o 409, nunca 500. Id mal formado o vacío → 400 `ID_INVALIDO`; id bien formado que no existe (ruta o cuerpo) → **400** `<ENTIDAD>_NO_ENCONTRADO`; **404 solo para un path que no existe**; denegación por rol o pertenencia → 403 `ACCESO_DENEGADO`. Cada error de negocio tiene **un código único** y un mensaje en español con tilde. No se usa 422. Nunca se parsea a ciegas lo que llega de afuera (petición, payload de evento, configuración): se valida y se rechaza con su código.
- **D2.1 — catálogo genérico**, idéntico en todos los servicios (`presentation/api/errores_genericos.py`); todo error responde `{ "codigo": "...", "mensaje": "..." }` y el detalle técnico va al log:

  | Caso | HTTP | `codigo` |
  |---|---|---|
  | Fallo inesperado (bug real), mensaje fijo | 500 | `ERROR_INTERNO` |
  | Base de datos o broker inalcanzable | 503 | `SERVICIO_NO_DISPONIBLE` |
  | Restricción única o FK sin índice con nombre de negocio | 409 | `CONFLICTO_DE_DATOS` |
  | Concurrencia optimista (este servicio no la produce) | 409 | `CONFLICTO_DE_CONCURRENCIA` |
  | Cuerpo ilegible, tipo incorrecto o enum desconocido al deserializar | 400 | `SOLICITUD_INVALIDA` |
  | Valor que rechaza un value object (`ValueError`) | 400 | `VALOR_INVALIDO` |
  | Id mal formado o vacío | 400 | `ID_INVALIDO` |
  | Longitud o rango excedido en la base | 400 | `DATO_FUERA_DE_RANGO` |
  | Cuerpo demasiado grande / Content-Type no soportado | 413 / 415 | `SOLICITUD_DEMASIADO_GRANDE` / `TIPO_DE_CONTENIDO_NO_SOPORTADO` |
  | Path inexistente / método no permitido | 404 / 405 | `RECURSO_NO_ENCONTRADO` / `METODO_NO_PERMITIDO` |
  | Sin token o token inválido | 401 | `NO_AUTENTICADO` |
  | Rol insuficiente o recurso ajeno | 403 | `ACCESO_DENEGADO` |
  | Límite de solicitudes (lo aplica el gateway; este servicio no lo produce) | 429 | `DEMASIADAS_SOLICITUDES` |

  Un error de negocio usa el código propio del catálogo de `docs/DESIGN.md` §13, nunca uno de esta tabla. Un índice con nombre de negocio responde con el código de su regla.
- **D3**: un agregado por transacción; lo que toca a otro viaja por evento.
- **D4**: cada regla del caso de estudio vive solo en su BC dueño. Catering es dueño del ciclo de vida del calendario (lo gobierna **el contrato**, no el plan: un plan cancelado no cancela un catering contratado), de la dirección por día, los días sin entrega y la anticipación de 2 días, y del corte D-1 que alimenta a producción.
- **D5**: todo cambio de estado que otro BC necesita conocer emite un evento, incluido el día de reposición.
- **D6**: nunca se inventa un dato faltante (`UUID` nulo, dirección «Por definir» sin estado explícito): es un estado del modelo (pendiente) o un error.
- **D7**: el «hoy» del negocio se calcula en `America/La_Paz` con un reloj inyectable (puerto `Reloj`), nunca con `date.today()` ni `datetime.now()` en Domain o Application. La hora real solo se admite en metadatos de infraestructura (`ocurrido_en` del outbox, recepción del inbox).
- **D8**: todo lo que se crea o se modifica guarda `fecha_creacion` y `fecha_modificacion`, como instante (`timestamptz`); las fija la capa de persistencia (nunca el handler) y se devuelven en **UTC-4** con `-04:00`.

**Mensajería (M).**
- **M1**: un único exchange topic durable `nurtricenter.events`; routing keys `<entidad>.<participio>` en snake_case; una cola `<servicio>.eventos` por servicio.
- **M2**: DLX `nurtricenter.events.dlx` con una cola `<cola>.dlq` por consumidor; un mensaje inválido o agotado nunca se descarta.
- **M3**: un fallo transitorio se reintenta una vez y después va a la DLQ; un payload que viola el contrato va directo a la DLQ, igual que uno que rechaza una regla de negocio (`CateringDomainError`): reintentarlo fallaría igual.
- **M4**: el Outbox se escribe en la misma transacción que el agregado; un relay lo publica con publisher confirms y `message_id` es el id de la fila de outbox. El relay toma las filas con `FOR UPDATE SKIP LOCKED` (cada fila la publica una sola réplica) y aparta una fila (`fallido_en`) tras 10 intentos fallidos con el broker disponible; una caída del broker no cuenta intentos.
- **M5**: el Inbox (`message_id`) y el efecto del manejador se guardan en una sola transacción.
- **M6**: los manejadores son además idempotentes.
- **M7**: ids UUID en texto, fechas de negocio `YYYY-MM-DD` (los instantes de auditoría, timestamp ISO 8601); cada evento conserva el estilo de su productor (Python snake_case, .NET camelCase) y los consumidores toleran los dos.
- **M8**: todo evento publicado tiene un consumidor con efecto o está marcado como informativo en el catálogo.

**Seguridad (S).**
- **S1**: el gateway es la única entrada pública.
- **S2**: el servicio vuelve a validar el JWT, con la autenticación activada por defecto.
- **S3**: cada endpoint declara sus roles.
- **S4**: con rol `paciente`, el servicio comprueba que el recurso sea suyo con el claim `paciente_id` (lo emite el gateway; sin él, 403). `sub` es el nombre de usuario, no el id del paciente.
- **S6**: secreto, issuer y audience salen de `JWT_SECRET`, `JWT_ISSUER` y `JWT_AUDIENCE`, comunes a todos los servicios, con el secreto sin valor por defecto: los secretos salen del `.env` (no versionado; `.env.example` con marcadores) junto con las credenciales de RabbitMQ y de la base, y el servicio o el compose no arrancan si falta uno (R-8). `JWT_ISSUER` y `JWT_AUDIENCE` **no son secretos**: tienen valor por defecto (`nurtricenter-gateway`, `nurtricenter-api`) en el compose y en la configuración, deben ser iguales en el gateway y en los seis servicios y el `.env` puede sobrescribirlos. Con la autenticación activada, sin `JWT_SECRET` la configuración no carga; los tests fijan el suyo en `tests/conftest.py`. `DATABASE_URL` (lleva la contraseña de la base) tampoco tiene valor por defecto: sin ella la configuración no carga (`tests/unit/infrastructure/test_settings.py`); los tests unitarios fijan una URL ficticia en `tests/conftest.py` y la integración usa `TEST_DATABASE_URL`.
- **S8**: autenticación por defecto; solo `/health` es anónimo. Un token con más de un `rol` (o un `rol` que no es texto) no tiene ningún rol → 403.
- El gateway aplica además su matriz de roles por ruta y método; un path o método que la matriz no declara cae en la ruta comodín solo-admin.

**Descubrimiento y salud (H).**
- **H1**: registro en Consul con el nombre que usa el gateway (cada instancia lo comprueba periódicamente y lo rehace si Consul lo perdió, R-1) y check HTTP sobre `/health`.
- **H2**: `/health` comprueba la base y el broker; es anónimo y responde 200 o 503 con `{"estado":"DISPONIBLE"|"NO_DISPONIBLE","componentes":[{"nombre":"baseDeDatos","estado":...},{"nombre":"broker","estado":...}]}`, sin descripciones ni excepciones.
- **H3** (DEBERÍA): `X-Correlation-Id` de punta a punta. Se acepta si cumple `^[A-Za-z0-9._-]{1,64}$`; si falta o no cumple se genera uno (nunca se rechaza) y vuelve en toda respuesta, también en los errores. Cada fila de outbox guarda `correlation_id` (el del contexto; sin contexto, uno nuevo) y el relay lo publica como propiedad AMQP `correlation_id` (una fila anterior sin valor sale con su `message_id`). El consumidor toma `correlation_id` del mensaje (si falta, su `message_id`) como contexto del manejador, y los eventos que emite lo heredan. Un job que escribe en el outbox abre un id nuevo por ejecución. Los logs de la petición y del mensaje lo incluyen.

**Clean Code y tests (K).**
- **K1**: lenguaje ubicuo del caso (Paciente, Plan, Calendario de entrega, Entrega, Dirección habitual…).
- **K2**: ninguna constante de negocio fija en un handler: un tipo, estado o duración viene del input o del modelo.
- **K3**: un caso de uso por acción y ninguna dependencia muerta sin documentar.
- **K4**: un test unitario por invariante, un test de contrato por evento publicado o consumido, y Outbox e Inbox con al menos un test de integración. Tests AAA, un comportamiento por test, fechas fijas, `assert` de pytest; la integración corre contra una base real, nunca en memoria.

## Testing

Antes de escribir cualquier test, cargá la skill correspondiente: `testing-catering` (unitarias), `integration-testing-catering` (integración) o `contract-testing-catering` (Pact). Los subagentes `test-writer`, `integration-test-writer` y `pact-writer` tienen alcances que no se solapan; respetalos.

- **AAA** con `# Arrange` / `# Act` / `# Assert` (`# Act / Assert` en un `pytest.raises`).
- Nombres en español: `test_<accion>_<condicion>_<resultado_esperado>`.
- `asyncio_mode = "auto"`: los tests `async def` **no** llevan decorador.
- Dobles: **siempre** `AsyncMock(spec=CalendarioEntregaRepository)` (fixture `calendario_repo_mock`); `Mock(spec=...)` para el servicio síncrono. `assert_awaited_once_with`, nunca `assert_called_once_with` en un `AsyncMock`.
- Cada rama de error cierra con `calendario_repo_mock.guardar.assert_not_awaited()`.
- Fechas fijas. En unitarias `date(2026, 1, …)` con `FECHA_SOLICITUD_VALIDA`; en integración calendarios en **2099** (modificables) o **2020** (nunca) — el guardián lo exige.
- Prohibido en `tests/unit/`: doblar `AsyncSession`, simular resultados de SQLAlchemy, levantar un cliente HTTP.
- **`tests/integration/`:** cero mocks; ningún test asume BD vacía; nada de `TRUNCATE`/`DELETE`/`DROP`; aislamiento por transacción reversible (`create_savepoint`). `test_convenciones_del_entorno.py` es el guardián: nunca lo relajes.
- Prohibido `# pragma: no cover` y bajar `fail_under`.
- Si cambiás un endpoint, actualizá el contrato Pact si otro servicio lo consume y las peticiones de catering de la colección Postman `NUR-TRICENTER-Defensa`, que vive en el repositorio ms-api-gateway (este servicio no tiene colección propia).

## Cómo trabajamos

- **Plan antes de código.** Todo cambio que no sea trivial se propone como plan concreto (qué regla, qué archivos, qué tests) y se espera la aprobación del usuario antes de escribir.
- **Test primero.** Para cada regla: test en rojo observado (RED), implementación, test en verde (GREEN).
- **Un test nunca se hace pasar tocando `src/` a ciegas.** Si un test revela que el código contradice la especificación, se aplica el protocolo de incoherencias. Si revela un bug, se escribe un test que documente el comportamiento actual y se dice (`tests/README.md` §8 lista los pendientes).
- **La documentación se actualiza en el mismo cambio que el código**: `docs/DESIGN.md`, README y esta guía cuando el cambio los toca.
- **Commits** solo cuando el usuario lo pide: Conventional Commits en español, en imperativo y sin punto final (`fix(catering): rechazar fechas fuera del rango admitido`), sin atribución de IA. El hook `commit-msg` (commitlint) lo valida.
- **Nunca** `git push`, `git reset --hard`, `git clean` ni borrados de datos (volúmenes, tablas, filas).
- Al cerrar un bloque: suite unitaria con cobertura (y la de integración si hay BD). Se informa el resultado real, incluido lo que no se pudo probar.

## Protocolo de incoherencias — parada obligatoria

Si dos fuentes se contradicen (esta guía, `docs/DESIGN.md`, el README o el código):

1. **Pará.** No la resuelvas por tu cuenta ni elijas la opción que te parezca mejor.
2. No escribas código que dependa del punto en disputa. Si podés avanzar con otra parte, seguí y dejalo aislado.
3. Registrala con la skill **`/incoherencia`**: agrega la entrada `INC-<n>` con estado `ABIERTA` en el `INCOHERENCIAS.md` global del repositorio de sistema `nurtricenter-doc-mod-6` (clonado al lado de este: `../nurtricenter-doc-mod-6/INCOHERENCIAS.md`). El archivo no existe hasta la primera incoherencia: la skill lo crea con su plantilla.
4. Empezá la respuesta con `⚠ INC-<n>`, con las opciones y tu recomendación.
5. **Solo el usuario decide.** Cuando decida, se anota su decisión en la entrada y pasa a `RESUELTA`.

Para auditar el repositorio completo, usá **`/verificar-coherencia`**: corre el chequeo determinista y el agente `auditor-coherencia` (solo lectura), muestra las candidatas y registra solo las que el usuario confirma.

Hooks de `.claude/settings.json`:

| Hook | Cuándo | Qué hace |
|---|---|---|
| `hooks/incoherencias_abiertas.py` | Al abrir sesión | Lista las entradas `ABIERTA` del `INCOHERENCIAS.md` global (`../nurtricenter-doc-mod-6/`, si existe) |
| `hooks/chequeos_reglas.py` | Después de cada `Edit`/`Write` | Grep sin IA de violaciones fáciles de reconocer: reloj real en domain/application (D7) y 201/204/422 (A5). Avisa y no bloquea. Con `--todos` revisa el repositorio entero |
