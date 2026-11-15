# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Qué es esto

`ms-catering` — microservicio del BC4 (Gestión de Catering) del sistema NUR-TRICENTER. FastAPI + SQLAlchemy async + PostgreSQL, esquema versionado con Alembic, Python >= 3.12, gestionado con **uv** (no pip, no poetry).

La documentación del proyecto está en español y los nombres de test también. Mantén ese idioma.

## Comandos

```bash
uv sync                                              # instalar (grupos dev + test)

docker compose up -d catering_db                     # solo la BD
uv run alembic upgrade head                          # el esquema lo crea Alembic, no el compose
uv run fastapi dev main.py                           # API en el host → :8000, docs en /docs
docker compose up -d                                 # stack completo (API en 8020, imagen publicada)

uv run pytest -q                                     # suite completa
uv run pytest tests/unit -q                          # unitarias (no necesitan BD)
uv run pytest -m integration -v                      # integración (necesita BD migrada)
uv run pytest -m contract -v                         # contratos Pact
uv run pytest -k "anticipacion" -v                   # filtrar por nombre
```

Cobertura — hay **dos** mediciones y no son intercambiables:

```bash
# OFICIAL (requisito del taller, >= 80 %): capa unitaria, sin BD. Da ~81 %.
uv run pytest tests/unit --cov --cov-report=term-missing \
    --cov-report=html:htmlcov-unit --cov-report=xml:coverage-unit.xml

# Suite completa con PostgreSQL levantado. Da ~98 %.
uv run pytest --cov --cov-report=term-missing --cov-report=html:htmlcov
```

No hay linter ni formateador configurados.

## Trampas del entorno

- **La BD escucha en el 5433.** Si Windows lo tiene reservado (Hyper-V), muévelo sin tocar archivos: `CATERING_DB_PORT=55433` para el compose y `DATABASE_URL` / `TEST_DATABASE_URL` apuntando a ese puerto.
- **BD levantada pero sin migrar** → las pruebas de integración se omiten (skip); corre `uv run alembic upgrade head`.
- **Cobertura en 0 %** → falta la instalación editable: `uv sync`.
- **`concurrency = ["greenlet", "thread"]`** en `[tool.coverage.run]` es obligatorio: sin él, las líneas tras cada `await session.execute()` no se trazan.
- **`fail_under = 80` aplica a cualquier invocación con `--cov`**; la medición oficial es `tests/unit` completo.
- **`htmlcov-unit/` y `coverage-unit.xml` no se versionan** (el `.gitignore` de la raíz ignora `htmlcov*/` y `coverage*.xml`): se regeneran localmente con el comando de arriba.
- **Imagen vigente: `betonavarro/ms-catering:0.2.0`** (outbox, RabbitMQ, Consul y JWT), construida por el compose (`build: .`). Si cambias `src/`, `docker compose up -d --build`. El `Dockerfile` excluye el grupo `test`.
- **El compose necesita la red externa `nurtricenter_net`**, que crea `../../ms-api-gateway` (Consul + RabbitMQ + gateway). En el host, Consul y RabbitMQ quedan **desactivados** por defecto (`CONSUL_URL`, `RABBITMQ_URL`). La autenticación está **activada** por defecto (S2): apagarla exige `AUTH_HABILITADA=false` explícito y solo en desarrollo.
- **FastAPI 0.13x** ya no expone las rutas de un router incluido en `app.routes`: usa `app.openapi()["paths"]` o `calendarios.router.routes`.

## Arquitectura

Clean Architecture + DDD + CQRS ligero. Dependencias hacia adentro: `presentation → application → domain`. El dominio es Python puro.

```
src/catering/
├── domain/          model/ (AR CalendarioEntrega + Entrega, DireccionHabitual, VOs, enums), exceptions/, repositories/ (puerto ABC), services/
├── application/     commands/ y queries/ (dataclasses frozen), use_cases/ (una clase por caso de uso)
├── infrastructure/  persistence/ (ORM, repo SQLAlchemy, repo en memoria), config/ (sin puerto hacia ms-pacientes: los datos de otros servicios llegan por eventos, A4)
└── presentation/    api/routers/calendarios.py, api/schemas/ (Pydantic + mapper), main.py (manejadores de excepción)
```

**Forma canónica de un caso de uso:** `obtener_por_id` → si `None`, `CalendarioNoEncontradoError` → método de dominio → `guardar`.

**El agregado se carga y se guarda completo.** Las colecciones de `CalendarioEntregaORM` son `lazy="raise"`; toda lectura pasa por `_EAGER` (`selectinload`). Nunca uses `session.get()` para el agregado.

**Inyección:** `_get_repo` del router anota el **puerto** (`CalendarioEntregaRepository`), no la implementación — hay un test que lo vigila. Depende de `get_db_session`, la hoja donde las pruebas de integración inyectan su sesión. `get_db_session` hace `commit` al salir y `rollback` ante excepción.

**Errores → HTTP (S19, S27):** `presentation/api/errores.py` responde siempre `{"codigo", "mensaje"}`. Cada `CateringDomainError` tiene su `codigo` único y el status sale de una sola tabla (`STATUS_POR_CODIGO`; un código que no esté ahí es 400). Los genéricos salen del catálogo común D2.1 (`errores_genericos.py`). Reglas de negocio, validación y **recurso inexistente** → **400** (D2: el 404 queda solo para un path que no existe; no hay 422), `ID_INVALIDO` para un UUID mal formado o vacío, 401 `NO_AUTENTICADO` y 403 `ACCESO_DENEGADO` con mensaje fijo, 409 conflictos, 413/415 (`limites.py`), 503 `SERVICIO_NO_DISPONIBLE` y 500 `ERROR_INTERNO` residual. **Todo éxito es 200 con JSON** (A5): las escrituras devuelven el calendario como su GET. **HTTP en camelCase** (`ModeloEntrada`/`ModeloSalida` en `schemas.py`); los eventos siguen en snake_case (M7). `_get_repo` usa `Depends(get_db_session, scope="function")`: el commit ocurre **antes** de la respuesta, así un fallo de la base nunca llega al cliente como 200.

**Seguridad (S2, S4):** `proteger` deja los claims en `request.state.usuario`. Con rol `paciente`, sin claim `paciente_id` (lo emite el gateway, INC-2) → 403, y un calendario ajeno → 403; admin y nutricionista no tienen restricción de pertenencia.

**Mensajería (M2, M3):** DLX `nurtricenter.events.dlx` y cola `ms-catering.eventos.dlq`. Contrato incumplido o regla de negocio → directo a la DLQ; fallo transitorio → un reintento y, si vuelve a fallar, a la DLQ. Si la cola ya existía sin argumentos, bórrala una vez en desarrollo (PRECONDITION_FAILED).

**Saga (S22) y corte D-1 (S11):** `servicio.contratado` responde `calendario.creado` (con `contrato_id`) o `calendario.rechazado`; `contrato.anulado` deja el calendario `DESCARTADO` (si llega antes que la contratación, queda en `contratos_anulados` y la contratación se rechaza con `CONTRATO_ANULADO`; sobre un calendario ya cerrado no hace nada). El job `TareaCorteEntregas` publica `entregas_del_dia.confirmadas` en la víspera desde `CORTE_HORA` (La Paz) y, antes de esa hora, recupera el corte de hoy si se perdió. La dirección que el paciente nunca definió es `DireccionEntrega.pendiente` (INC-3) y viaja como `direccion_pendiente`. En el consumidor, solo el choque con `eventos_procesados_pkey` es "ya procesado"; otra `IntegrityError` es transitoria.

**Reloj (S21) y auditoría (S23):** el "hoy" sale del puerto `Reloj` (`application/reloj.py`, America/La_Paz); nunca `date.today()` en la lógica. `fecha_creacion`/`fecha_modificacion` las fija `infrastructure/persistence/auditoria.py` (before_flush) y se devuelven con `-04:00`; un cambio en una fila hija o en su objeto de valor mueve la fecha del calendario.

## Invariantes de negocio que conviene saber de memoria

- **Anticipación mínima: 2 días** (`fecha_entrega - fecha_solicitud >= 2`). La fecha de solicitud es `Reloj.hoy_negocio()` (La Paz), inyectada en el router por `_get_reloj`.
- **Creación (T17):** 15 o 30 días (I-C1), `fecha_fin >= fecha_inicio` y fechas entre 2000-01-01 y 2099-12-31 (I-C2), y un solo calendario activo por paciente (I-C3, también índice único parcial en la base).
- Una sola dirección habitual principal (I-C4): registrar otra principal desmarca la anterior.
- Orden de las guardas al modificar un día: calendario ACTIVO → fecha en rango → anticipación → entrega existe → entrega PROGRAMADA.
- Solo una entrega `PROGRAMADA` es modificable.
- `cancelar_calendario` cancela en cascada solo las `PROGRAMADA` (respeta `SIN_ENTREGA` y `ENTREGADA`).
- `PAUSADO` no tiene método de dominio: solo llega por rehidratación.
- Nombres de dirección habitual: comparación **exacta** (distingue mayúsculas).
- La factoría `crear()` genera una entrega por día y valida I-C1..I-C3; el constructor (rehidratación) no valida. Es deliberado: `construir_calendario` lo usa para rangos cortos en los tests.

## Testing

Antes de escribir cualquier test, carga la skill correspondiente: `testing-catering` (unitarias), `integration-testing-catering` (integración) o `contract-testing-catering` (Pact).

- **AAA** con `# Arrange` / `# Act` / `# Assert` (`# Act / Assert` en un `pytest.raises`).
- Nombres en español: `test_<accion>_<condicion>_<resultado_esperado>`.
- `asyncio_mode = "auto"`: los tests `async def` **no** llevan decorador.
- Dobles: **siempre** `AsyncMock(spec=CalendarioEntregaRepository)` (fixture `calendario_repo_mock`); `Mock(spec=...)` para el servicio síncrono.
- `assert_awaited_once_with`, nunca `assert_called_once_with` en un `AsyncMock`.
- Cada rama de error cierra con `calendario_repo_mock.guardar.assert_not_awaited()`.
- Fechas fijas. En unitarias `date(2026, 1, …)` con `FECHA_SOLICITUD_VALIDA`; en integración calendarios en **2099** (modificables) o **2020** (nunca) — el guardián lo exige.

| Qué | Dónde |
|---|---|
| Dominio, casos de uso | `tests/unit/domain/`, `tests/unit/application/` |
| Mapper, tabla excepción→HTTP, composición | `tests/unit/presentation/` |
| Repo en memoria, mapeo dominio↔ORM | `tests/unit/infrastructure/` |
| Cuerpos de endpoint, SQL del repositorio | `tests/integration/` |
| Forma de los mensajes entre servicios | `tests/contract/` |

Prohibido en `tests/unit/`: doblar `AsyncSession`, simular resultados de SQLAlchemy, levantar un cliente HTTP.

**Reglas duras de `tests/integration/`:** cero mocks; ningún test asume BD vacía; nada de `TRUNCATE`/`DELETE`/`DROP`; aislamiento por transacción reversible (`create_savepoint`) en la fixture `cliente`. `test_convenciones_del_entorno.py` es el guardián (11 tests) — nunca lo relajes.

Si cambias un endpoint, actualiza el contrato Pact si lo consume otro servicio y las peticiones de catering de `ms-api-gateway/pruebas/postman/NUR-TRICENTER-Defensa.postman_collection.json` (la colección propia se retiró en P8d).

## Restricciones

- **No modifiques `src/` para hacer pasar un test.** Si un test revela un bug, escribe un test que documente el comportamiento actual y dilo (tests/README.md §8 lista los pendientes).
- No uses `# pragma: no cover` ni bajes `fail_under`.
- Los subagentes `test-writer`, `integration-test-writer` y `pact-writer` tienen alcances que no se solapan; respétalos.
