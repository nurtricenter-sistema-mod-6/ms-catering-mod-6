# Pruebas — ms-catering

Suite de pruebas del BC4 – Gestión de Catering. Aplica al caso de estudio los
tres talleres del módulo de testing, con la misma arquitectura que
`ms-plan-nutricional`:

- **Taller de Unit Tests** → `tests/unit/`, sin base de datos.
- **Taller de Integration Tests** → `tests/integration/`, contra la API y PostgreSQL reales; incluye el
  guardián del entorno (sección 10).
- **Taller de Contract Testing (Pact)** → `tests/contract/`: interacciones del consumidor simulado
  `app-paciente`, verificación del provider y guardián estático (sección 11).

La cobertura oficial se mide solo con las unitarias (umbral `fail_under = 80`); la sección 7 explica cómo.

---

## 1. Qué se prueba y qué no

| Capa | Pruebas unitarias | Pruebas de integración |
|---|---|---|
| `domain/` | **Sí**, con objetos reales | Indirectamente, a través de la API |
| `application/use_cases/` | **Sí**, repositorio mockeado | Indirectamente, a través de la API |
| `infrastructure/` — consumidor, manejadores, outbox, Consul, reloj, settings, correlación, repo en memoria, mapeo ORM | **Sí**, sin red ni sesión | Outbox, inbox y DLQ con la base real |
| `infrastructure/` — repositorio SQLAlchemy | No — requiere PostgreSQL | **Sí** — `guardar`/consultas reales, `commit`/`rollback` |
| `presentation/` — mapper, excepciones, seguridad, límites, correlación, composición | **Sí**, sin HTTP ni base de datos | — |
| `presentation/` — cuerpos de endpoint | No — es la frontera HTTP | **Sí** — router, `Depends` y errores en petición real |

**Cada capa se prueba con la herramienta que le corresponde.** Las reglas de
negocio se verifican una sola vez, en las unitarias; las de integración no las
repiten, sino que comprueban el *cableado* entre capas, que es justo lo que un
mock oculta.

Lo que decide la frontera no es la capa, sino el **I/O**. Las funciones de mapeo
dominio↔ORM viven en `infrastructure/`, pero construir una instancia ORM en
memoria no abre ninguna sesión: son funciones puras y se prueban como unitarias
(`test_mapeo_orm.py`). Los métodos del repositorio que ejecutan SQL, no.

---

## 2. Cómo ejecutar

```bash
uv sync                                   # dev + test

uv run pytest -q                          # toda la suite
uv run pytest tests/unit -q               # solo unitarias
uv run pytest -m integration -v           # solo integración
uv run pytest -m contract -v              # solo contratos
uv run pytest tests/unit/domain/test_calendario_entrega.py -v
uv run pytest -k "anticipacion" -v
```

> **Las unitarias no necesitan PostgreSQL.** Con la base apagada, `uv run pytest`
> omite (skip) las de integración y la verificación del provider: no fallan.

La integración y la verificación del provider necesitan la BD **con el esquema
aplicado** (lo crea Alembic, no el docker-compose):

```bash
docker compose up -d catering_db
uv run alembic upgrade head
```

> **Trampa de Windows:** Hyper-V/WinNAT puede reservar un rango de puertos que
> incluya el 5433 (`netsh int ipv4 show excludedportrange protocol=tcp`). Si
> `docker compose up` falla con *"An attempt was made to access a socket in a way
> forbidden"*, mueve el puerto sin tocar archivos:
>
> ```powershell
> $env:CATERING_DB_PORT = "55433"
> docker compose up -d catering_db
> $env:DATABASE_URL = "postgresql+asyncpg://postgres:<CATERING_DB_PASSWORD>@localhost:55433/db_catering"
> uv run alembic upgrade head
> $env:TEST_DATABASE_URL = $env:DATABASE_URL
> uv run pytest
> ```

---

## 3. Estructura

```
tests/
├── conftest.py                       # fixtures de las UNITARIAS (builders + mock del puerto)
├── unit/
│   ├── domain/                       # espeja src/catering/domain/
│   │   ├── test_value_objects.py     # DireccionEntrega, AnticipacionMinima, DiaSinEntrega, Etiqueta
│   │   ├── test_entrega.py           # Entrega y DireccionHabitual
│   │   ├── test_calendario_entrega.py   # Aggregate Root: HU-26/27/28/30 y ciclo de vida
│   │   ├── test_calendario_creacion_y_saga.py   # I-C1..I-C3, crear_para_contrato, descartar
│   │   ├── test_eventos_calendario.py   # eventos de dominio (incluida la reposición)
│   │   └── test_catering_services.py    # ValidadorCambioCalendarioService
│   ├── application/                  # un archivo por caso de uso + test_queries.py
│   ├── presentation/                 # solo lo que NO hace I/O
│   │   ├── test_mappers.py · test_mappers_auditoria.py
│   │   ├── test_exception_handlers.py · test_limites.py · test_security.py
│   │   ├── test_correlacion_middleware.py · test_documentacion.py · test_lifespan.py
│   │   └── test_composicion_de_la_app.py
│   └── infrastructure/
│       ├── test_consumidor.py · test_manejadores.py · test_eventos_integracion.py
│       ├── test_outbox_relay.py · test_registro_consul.py · test_correlacion.py
│       ├── test_reloj.py · test_settings.py
│       ├── test_calendario_repository_mock.py
│       └── test_mapeo_orm.py
├── integration/                      # se organiza por flujo, no por capa
│   ├── conftest.py                   # motor, transacción reversible y cliente HTTP
│   ├── test_calendarios_api_flujo_correcto.py
│   ├── test_calendarios_api_flujo_incorrecto.py
│   ├── test_errores_y_seguridad.py · test_respuestas_api.py · test_auditoria_api.py
│   ├── test_saga_corte_y_auditoria.py · test_consumidor_inbox_dlq.py
│   ├── test_outbox_relay.py · test_correlacion.py
│   └── test_convenciones_del_entorno.py   # guardián (sección 10.3)
└── contract/                         # se organiza por rol
    ├── conftest.py                   # carpeta pacts/, contrato_limpio, mock_server
    ├── consumer/
    │   ├── cliente_calendarios.py                  # cliente de "app-paciente"
    │   └── test_app_paciente_consume_calendarios.py
    ├── provider/
    │   ├── app_provider.py                         # app real + provider states
    │   └── test_verificar_calendarios_provider.py
    └── test_convenciones_contrato.py               # guardián (sección 11.2)
```

`tests/conftest.py` centraliza lo que se repetiría en cada unitaria:

- **Builders de dominio** — `construir_calendario()`, `direccion_domicilio`,
  `direccion_trabajo`. Varían solo lo que interesa:
  `construir_calendario(estado=EstadoCalendario.CANCELADO, plan_nutricional_id=uuid4())`.
- **Constantes de fecha** — `FECHA_INICIO`, `FECHA_FIN` y `FECHA_SOLICITUD_VALIDA`
  (con anticipación de sobra para cualquier día del calendario por defecto).
- **Mock del puerto** — `calendario_repo_mock = AsyncMock(spec=CalendarioEntregaRepository)`.

---

## 4. Qué es un mock y por qué se usa aquí

Los casos de uso reciben el repositorio por **inyección de dependencias**:

```python
class CambiarDireccionEntregaUseCase:
    def __init__(self, repo: CalendarioEntregaRepository) -> None:
        self._repo = repo
```

El repositorio real habla con PostgreSQL. Un **mock** ocupa su lugar y permite:

```python
calendario_repo_mock.obtener_por_id.return_value = calendario      # controlar la entrada
calendario_repo_mock.guardar.assert_awaited_once_with(calendario)  # verificar la salida
```

`spec=` es obligatorio: sin él, `repo.obtner_por_id()` devolvería otro mock y el
test pasaría en verde ocultando el error
(`test_el_mock_con_spec_rechaza_metodos_que_no_existen_en_el_puerto`).

**Regla del camino de error:** todo test que comprueba un error afirma además que
no se persistió nada:

```python
with pytest.raises(CalendarioNoEncontradoError):
    await caso_de_uso.ejecutar(cmd)

calendario_repo_mock.guardar.assert_not_awaited()
```

| Necesito… | Cómo |
|---|---|
| Que devuelva un valor fijo | `mock.metodo.return_value = calendario` |
| Que devuelva "no existe" | `mock.metodo.return_value = None` |
| Que lance una excepción | `mock.metodo.side_effect = ErrorDeDominio(...)` |
| Verificar una llamada exacta | `mock.metodo.assert_awaited_once_with(id)` |
| Verificar que NO se llamó | `mock.metodo.assert_not_awaited()` |
| Contar llamadas | `mock.metodo.await_count == 2` |
| Doblar un servicio **síncrono** | `Mock(spec=ValidadorCambioCalendarioService)` + `assert_called_once_with` |

Patrón de referencia: `tests/unit/application/test_cambiar_direccion_entrega.py`.

---

## 5. Patrón AAA y convención de nombres

Cada test tiene tres bloques `# Arrange` / `# Act` / `# Assert` (fusionados en
`# Act / Assert` cuando coinciden en un `pytest.raises`). Los nombres siguen
`test_<accion>_<condicion>_<resultado_esperado>`, en español, para que la salida
de pytest se lea como una especificación:

```python
def test_cambiar_direccion_sin_dos_dias_de_anticipacion_lanza_error_y_no_cambia_nada(...):
```

Las variantes del mismo comportamiento se agrupan con `@pytest.mark.parametrize`
(los tres estados inactivos, las fechas límite de la anticipación, etc.).

**Fechas fijas siempre** (`date(2026, 1, 1)`), nunca `date.today()`.

---

## 6. Inventario de la suite

### Capa unitaria

| Archivo | Qué cubre |
|---|---|
| `unit/domain/test_calendario_creacion_y_saga.py` | Creación del calendario (I-C1..I-C3) y saga (`crear_para_contrato`, `descartar`) |
| `unit/domain/test_eventos_calendario.py` | Eventos de dominio del calendario, incluido el día de reposición |
| `unit/domain/test_calendario_entrega.py` | Factoría, copias defensivas, HU-26/27/28/30, orden de las guardas, ciclo de vida |
| `unit/domain/test_value_objects.py` | Validación de dirección, regla de 2 días con sus límites, inmutabilidad |
| `unit/domain/test_entrega.py` | Entidad `Entrega` (estado modificable, mutaciones) y `DireccionHabitual` |
| `unit/domain/test_catering_services.py` | `puede_modificar` y `dias_restantes_para_modificar`, coherentes entre sí |
| `unit/application/` | 7 casos de uso (incluido el corte D-1) + query handlers: camino feliz y **todas** las ramas de error con `guardar.assert_not_awaited()` |
| `unit/presentation/test_exception_handlers.py` | Tabla excepción → `(status, codigo)` y red de seguridad de manejadores |
| `unit/presentation/test_mappers.py`, `test_mappers_auditoria.py` | `calendario_to_response`: aplanado del VO, enums a texto, campos no publicados, fechas en `-04:00` |
| `unit/presentation/test_composicion_de_la_app.py` | Endpoints del contrato, OpenAPI, orden de rutas, inyección por puerto, engine, `/health` |
| `unit/presentation/test_security.py`, `test_limites.py`, `test_lifespan.py`, `test_documentacion.py`, `test_correlacion_middleware.py` | JWT, roles y pertenencia; 413/415; procesos de fondo; `/docs` solo en desarrollo; `X-Correlation-Id` |
| `unit/infrastructure/test_consumidor.py`, `test_manejadores.py`, `test_eventos_integracion.py` | Política M3 (`decidir`), reacciones a cada evento consumido y traducción a mensajes |
| `unit/infrastructure/test_outbox_relay.py`, `test_registro_consul.py`, `test_correlacion.py`, `test_reloj.py`, `test_settings.py` | Relay del outbox, mantenedor del registro en Consul, contexto de correlación, reloj de La Paz y configuración |
| `unit/infrastructure/test_mapeo_orm.py` | Ida y vuelta dominio↔ORM, restricciones del esquema, `lazy="raise"` |
| `unit/infrastructure/test_calendario_repository_mock.py` | Repositorio en memoria (almacén compartido) |

### Capa de integración

| Archivo | Qué cubre |
|---|---|
| `integration/test_calendarios_api_flujo_incorrecto.py` | 400 / 409 con su `codigo` (D2, D2.1), ausencia de escritura tras el fallo |
| `integration/test_convenciones_del_entorno.py` | Guardián: mocks, borrados, aislamiento, naming, fechas |
| `integration/test_calendarios_api_flujo_correcto.py` | Ciclo de vida completo, consolidado HU-29, verificación HU-28, aislamiento |
| `integration/test_errores_y_seguridad.py` | Errores del catálogo y seguridad (401/403, S3, S4), `/health` |
| `integration/test_respuestas_api.py` | Estándar común de respuestas (200 con JSON, camelCase) |
| `integration/test_saga_corte_y_auditoria.py` | Saga de contratación, corte D-1 y auditoría de fechas |
| `integration/test_consumidor_inbox_dlq.py` | Consumidor, Inbox y DLQ |
| `integration/test_auditoria_api.py` | Fechas de auditoría en `-04:00` |
| `integration/test_outbox_relay.py` | Relay del outbox: tope de intentos, broker caído y fallo único (el broker es un exchange falso; la base, la real) |
| `integration/test_correlacion.py` | H3: cabecera en éxitos y errores; `correlation_id` del outbox desde petición, mensaje, job y sin contexto |

### Capa de contrato

| Archivo | Qué cubre |
|---|---|
| `contract/consumer/test_app_paciente_consume_calendarios.py` | Interacciones de `app-paciente` (sección 11.1) |
| `contract/provider/test_verificar_calendarios_provider.py` | Verificación del provider contra el pact |
| `contract/test_convenciones_contrato.py` | Guardián estático |

---

## 7. Cobertura

### 7.1 Reporte oficial — solo unitarias

```powershell
uv run pytest tests/unit --cov --cov-report=term-missing `
    --cov-report=html:htmlcov-unit --cov-report=xml:coverage-unit.xml
# htmlcov-unit/ y coverage-unit.xml no se versionan: se regeneran con este comando
```

No necesita PostgreSQL. Lo que queda fuera por definición son
los cuerpos de los endpoints, el SQL del repositorio, `get_db_session` y el
`lifespan`.

### 7.2 Suite completa

```bash
uv run pytest --cov --cov-report=term-missing --cov-report=html:htmlcov
```

Con integración y contrato ejecutándose la cobertura sube respecto de la capa
unitaria (el repositorio SQLAlchemy y los endpoints solo se recorren ahí).

### 7.3 Dos trampas de medición

- **Cobertura de cableado vs. de comportamiento.** Importar `presentation.api.main`
  arrastra router, repositorio, ORM y esquemas, y sus líneas de módulo cuentan como
  cubiertas. Los tests de `test_composicion_de_la_app.py` afirman ese cableado,
  pero el comportamiento del repositorio y de los endpoints solo lo prueban las de
  integración. No presentes la cobertura unitaria como si el repositorio estuviera probado.
- **`concurrency = ["greenlet", "thread"]` es obligatorio** en `pyproject.toml`.
  SQLAlchemy asyncio reanuda el código tras cada `await session.execute()` dentro
  de un greenlet; sin declararlo, coverage.py deja de trazar esas líneas y el
  repositorio aparece casi sin cubrir aunque la integración lo recorre entero.

### 7.4 Umbral

`fail_under = 80` se aplica a **cualquier** invocación con `--cov`: medir una
subcarpeta suelta fallará aunque sus tests pasen. La medición oficial es
`tests/unit` completo. `htmlcov-unit/` y `coverage-unit.xml` **no se versionan**
(el `.gitignore` de la raíz ignora `htmlcov*/` y `coverage*.xml`): se regeneran
localmente con el comando de §7.1.

---

## 8. Hallazgos pendientes

Comportamientos que no coinciden con las historias de usuario y **no se corrigieron en `src/`**:
cada uno tiene un test que fija el comportamiento actual y lo documenta en su docstring. Si se
corrige, ese test fallará y habrá que actualizarlo a propósito.

| # | Hallazgo | Efecto | Test que lo fija |
|---|---|---|---|
| 1 | `registrar_direccion_habitual` no llama a `_verificar_activo()` | Se pueden registrar direcciones en un calendario cancelado | `test_registrar_direccion_habitual_en_un_calendario_cancelado_esta_permitido` |
| 2 | La `Etiqueta` se escribe en el ORM pero no se reconstruye al leer | `tiene_etiqueta` siempre `False` tras leer de la base | `test_la_etiqueta_se_escribe_en_el_orm_pero_no_se_reconstruye_al_leer` |
| 3 | `Entrega` no valida sus transiciones | Una entrega cancelada puede marcarse entregada (hoy no expuesto) | `test_una_entrega_cancelada_puede_marcarse_entregada_porque_la_entidad_no_valida` |

**Carga del agregado.** Con `AsyncSession` una carga perezosa no puede hacer I/O
(`MissingGreenlet` → 500), y ninguna unitaria lo ve porque el mock del repositorio no ejecuta
`guardar()`. Por eso `guardar()` recarga el agregado completo con `select(...).options(*_EAGER)`
(`selectinload`, no `joinedload`: tres JOIN sobre colecciones multiplicarían filas) y las
colecciones de `CalendarioEntregaORM` declaran `lazy="raise"`. Lo cubren el flujo correcto de
integración y `test_las_colecciones_del_agregado_prohiben_la_carga_perezosa_implicita`.

---

## 9. Entorno de pruebas para IA

| Pieza | Unitarias | Integración | Contrato |
|---|---|---|---|
| **Subagente** — *quién* | `.claude/agents/test-writer.md` | `.claude/agents/integration-test-writer.md` | `.claude/agents/pact-writer.md` |
| **Skill** — *cómo* | `.claude/skills/testing-catering/` | `.claude/skills/integration-testing-catering/` | `.claude/skills/contract-testing-catering/` |
| **Guardián** — *quién lo comprueba* | — | `test_convenciones_del_entorno.py` | `test_convenciones_contrato.py` |

Los alcances no se solapan: el `test-writer` no toca `tests/integration/`,
`tests/contract/`; el `integration-test-writer` no toca `tests/unit/`
ni `tests/conftest.py`; el `pact-writer` solo `tests/contract/` y `pacts/` (no hay
adaptadores HTTP, A4). Ninguno puede modificar `src/` para hacer pasar un test, añadir
`# pragma: no cover` ni relajar un guardián.

---

## 10. Pruebas de integración

### 10.1 Qué cambia respecto a una unitaria

|  | Unitaria | Integración |
|---|---|---|
| Dobles de prueba | `AsyncMock(spec=Puerto)` | **Ninguno** |
| Base de datos | No se usa | PostgreSQL real |
| Punto de entrada | El caso de uso, en Python | Una petición HTTP |
| Qué demuestra | Que la **regla de negocio** es correcta | Que el **cableado** entre capas funciona |

```
HTTP → router → caso de uso → repositorio SQLAlchemy → PostgreSQL → HTTP
```

### 10.2 Los dos flujos

**Flujo correcto** — un test largo, deliberadamente: partirlo rompería lo que se
quiere demostrar, que el estado sobrevive de una petición a la siguiente.

```
POST   /calendarios                                    → 200  15 entregas PROGRAMADAS
GET    /calendarios/{id}                               → 200
PATCH  /calendarios/{id}/entregas/2099-01-03/direccion → 200  + GET: solo cambió ese día
POST   /calendarios/{id}/direcciones   {trabajo}       → 200  + GET direcciones
PATCH  /calendarios/{id}/entregas/2099-01-06/direccion-habitual → 200
PATCH  /calendarios/{id}/entregas/2099-01-10/sin-entrega        → 200
GET    /calendarios/paciente/{paciente_id}             → 200
DELETE /calendarios/{id}                               → 200  + GET: cascada correcta
```

Toda escritura responde 200 con el calendario tal como lo devuelve su GET, y los
nombres JSON van en camelCase (A5): `test_respuestas_api.py` compara cada
escritura con su GET.

**Flujo incorrecto:**

| Escenario | Respuesta |
|---|---|
| Calendario / entregas inexistentes | 400 `CALENDARIO_NO_ENCONTRADO` (D2: el 404 es solo para un path) |
| Paciente sin calendario activo | 400 `PACIENTE_SIN_CALENDARIO_ACTIVO` |
| Modificar o cancelar un calendario inexistente | 400 `CALENDARIO_NO_ENCONTRADO` |
| Marcar dos veces el mismo día · cambiar un día sin entrega | 409 `ENTREGA_NO_MODIFICABLE` |
| Modificar o re-cancelar un calendario cancelado | 409 `CALENDARIO_INACTIVO` |
| Dirección habitual duplicada | 409 `DIRECCION_HABITUAL_DUPLICADA` |
| Cambio sin 2 días de anticipación (HU-28) | 400 `ANTICIPACION_INSUFICIENTE` |
| Fecha fuera del calendario | 400 `FECHA_FUERA_DE_RANGO` |
| Sin `pacienteId` · fecha mal formada | 400 `SOLICITUD_INVALIDA` |
| UUID mal formado en la ruta · paciente vacío | 400 `ID_INVALIDO` |
| Duración distinta de 15 o 30 días · fin antes del inicio · fuera de 2000–2099 | 400 `DURACION_INVALIDA` / `FECHAS_INVALIDAS` / `FECHA_FUERA_DEL_RANGO_ADMITIDO` |
| Cuerpo de más de 1 MiB · cuerpo que no es JSON | 413 `SOLICITUD_DEMASIADO_GRANDE` · 415 `TIPO_DE_CONTENIDO_NO_SOPORTADO` |
| Segundo calendario activo del mismo paciente | 409 `CALENDARIO_SOLAPADO` |
| Sin token · rol o calendario ajeno | 401 `NO_AUTENTICADO` · 403 `ACCESO_DENEGADO` |

Cada camino de error termina releyendo el recurso: es el equivalente integrado de
`guardar.assert_not_awaited()`, y prueba de verdad que el `rollback` funciona.

### 10.3 Las fechas y la regla de los 2 días

Los endpoints de modificación usan `Reloj.hoy_negocio()` (America/La_Paz, D7) como fecha de solicitud (el
cliente no la envía). Para que ningún test dependa del día en que se ejecuta, los
calendarios de integración están en **2099** (siempre modificables) o en **2020**
(nunca). El guardián lo exige (`test_los_calendarios_de_prueba_estan_en_fechas_lejanas_al_presente`).

### 10.4 Cómo se montan (`tests/integration/conftest.py`)

1. **Una sola base, y no se ensucia.** Se usa `db_catering`, la de desarrollo.
   Cada test corre dentro de una transacción externa; las sesiones de la app usan
   `join_transaction_mode="create_savepoint"`, así que su `commit()` solo libera un
   SAVEPOINT, y al final un `rollback()` lo deshace todo. Los tests
   `test_aislamiento_paso_1_*` y `test_aislamiento_paso_2_*` lo demuestran.
2. **Un solo punto de inyección:** `app.dependency_overrides[get_db_session]`.
3. **Sin uvicorn:** `httpx.AsyncClient` + `ASGITransport`.
4. **Skip limpio:** si PostgreSQL no responde **o no está migrado**, `comprobar_bd`
   hace `pytest.skip`.

**Comprobar que no ensucian:**

```powershell
docker compose exec catering_db psql -U postgres -d db_catering -t -c "SELECT count(*) FROM calendarios_entrega;"
uv run pytest tests/integration -q
docker compose exec catering_db psql -U postgres -d db_catering -t -c "SELECT count(*) FROM calendarios_entrega;"
```

### 10.5 Postman

El servicio no tiene colección propia de Postman. El flujo de catering contra
el sistema levantado lo prueba la colección `NUR-TRICENTER-Defensa`, que vive en el
repositorio ms-api-gateway.

---

## 11. Contract testing con Pact

### 11.1 Relaciones cubiertas

```
app-paciente ──────▶ ms-catering        ✅ verificado en este repo
  GET /calendarios/{id}                → 200 (calendario con entregas y direcciones)
  GET /calendarios/paciente/{id}       → 200 (calendario activo del paciente, HU-25)
  GET /calendarios/{id}                → 400 CALENDARIO_NO_ENCONTRADO
```

- `app-paciente` es un consumer simulado; su cliente es `ClienteCalendarios`.
- ms-catering no consume ningún endpoint de otro servicio. No hay adaptador HTTP hacia ms-pacientes: A4 prohíbe el HTTP síncrono entre servicios.

### 11.2 Cómo se verifica el provider sin ensuciar la base

`tests/contract/provider/app_provider.py` monta la app real dentro de una app de
verificación con una transacción externa (revertida al apagar uvicorn) y la ruta
`POST /_pact/provider-states`, que abre un SAVEPOINT por interacción y lo revierte
en el `teardown`. Esa ruta **nunca** existe en `src/` (el guardián lo vigila).

### 11.3 Cómo ejecutar

```bash
uv run pytest tests/contract/consumer -v                       # 1. genera pacts/
uv run pytest tests/contract/provider -v                       # 2. verifica (requiere PostgreSQL)
uv run pytest tests/contract/test_convenciones_contrato.py -v  # 3. guardián (sin Docker)
```

**Prueba negativa.** Si el consumer pasa a esperar `total_dias_contratados` en vez
de `total_dias`, la verificación falla con:

```
$ -> Actual map is missing the following keys: total_dias_contratados
```

### 11.4 Problemas conocidos

- **Falso `Missing request` en Windows** → usar `mock_server(pact)`, nunca `pact.serve()`.
- **`match.date` usa formato strftime** (`%Y-%m-%d`).
- **`Verifier` usa `localhost`** → `Verifier(PROVIDER, host="127.0.0.1")`.
- **Campos opcionales:** `referencia`, `zona` y `plan_nutricional_id` pueden ser
  `null`; el estado del provider los crea con valor para que los matchers de tipo
  apliquen.
