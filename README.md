# ms-catering — BC5 Gestión de Catering

**Sistema:** NUR-TRICENTER — Sistema Integral de Gestión Nutricional  
**Responsable:** Luis Humberto Navarro Ribeiro  
**Bounded Context:** BC5 – Gestión de Catering

---

## Descripción

Este microservicio administra el **calendario de entregas del servicio de catering** por paciente.
Permite al paciente configurar qué días recibe su alimentación, en qué dirección y con qué horario,
garantizando que cualquier cambio se realice con la anticipación mínima requerida (2 días).

---

## Bounded Context y Lenguaje Ubicuo

| Término | Definición |
|---|---|
| **Calendario de Entrega** | Planificación de los días en que el paciente recibirá su alimentación durante el período contratado. |
| **Entrega** | Entrega diaria de paquetes de alimentación programada para un paciente en una dirección específica. |
| **Dirección de Entrega** | Ubicación física donde se entregará el paquete en un día concreto. |
| **Dirección Habitual** | Dirección registrada y nombrada (ej. "trabajo", "domicilio") que el paciente puede reutilizar fácilmente. |
| **Cambio de Dirección** | Modificación de la dirección de entrega de un día particular. Requiere anticipación mínima de 2 días. |
| **Día de No Entrega** | Día marcado por el paciente en el que no desea recibir su alimentación. |
| **Anticipación Mínima** | Plazo de 2 días requerido para registrar cualquier cambio en el calendario. |
| **Paquete de Alimentación** | Conjunto de preparaciones envasadas y etiquetadas, listas para entregar al paciente. |
| **Etiqueta** | Identificación del paquete con nombre del paciente, dirección de entrega y número de identificación. |

---

## Historias de Usuario cubiertas

| HU | Requisito | Método del dominio |
|----|-----------|-------------------|
| HU-25 | Consultar calendario de entregas | `GET /calendarios/{id}` → query handler |
| HU-26 | Cambiar dirección de un día específico (≥2 días anticipación) | `CalendarioEntrega.cambiar_direccion_entrega()` |
| HU-27 | Marcar un día como sin entrega | `CalendarioEntrega.marcar_dia_sin_entrega()` |
| HU-28 | Validar y rechazar cambios con menos de 2 días de anticipación | `AnticipacionMinima.es_valida()` + `_verificar_anticipacion()` |
| HU-29 | Visualizar calendario consolidado de todos los pacientes (admin) | `GET /calendarios` → query handler |
| HU-30 | Registrar múltiples direcciones habituales y asignarlas al calendario | `CalendarioEntrega.registrar_direccion_habitual()` + `asignar_direccion_habitual_a_dia()` |

---

## Diagrama de Clases

```mermaid
classDiagram
    direction TB

    class CalendarioEntrega {
        +UUID id
        +UUID paciente_id
        +date fecha_inicio
        +date fecha_fin
        +EstadoCalendario estado
        +UUID plan_nutricional_id
        +crear(paciente_id, fecha_inicio, fecha_fin, direccion_default) CalendarioEntrega$
        +cambiar_direccion_entrega(fecha, nueva_direccion, fecha_solicitud)
        +marcar_dia_sin_entrega(fecha, fecha_solicitud, motivo)
        +asignar_direccion_habitual_a_dia(fecha, nombre_direccion, fecha_solicitud)
        +registrar_direccion_habitual(nombre, direccion, es_principal)
        +completar_calendario()
        +cancelar_calendario()
    }

    class Entrega {
        +UUID id
        +UUID calendario_id
        +date fecha
        +EstadoEntrega estado
        +UUID plan_nutricional_id
        +crear(calendario_id, fecha, direccion) Entrega$
        +cambiar_direccion(nueva_direccion)
        +marcar_sin_entrega()
        +cancelar()
        +registrar_entrega()
        +es_modificable() bool
    }

    class DireccionHabitual {
        +UUID id
        +UUID calendario_id
        +UUID paciente_id
        +str nombre
        +bool es_principal
        +crear(calendario_id, paciente_id, nombre, direccion, es_principal) DireccionHabitual$
    }

    class DireccionEntrega {
        <<Value Object>>
        +str direccion
        +str referencia
        +str zona
        +Decimal latitud
        +Decimal longitud
    }

    class AnticipacionMinima {
        <<Value Object>>
        +int DIAS_REQUERIDOS = 2
        +es_valida(fecha_entrega, fecha_solicitud) bool
        +dias_restantes(fecha_entrega, fecha_solicitud) int
    }

    class DiaSinEntrega {
        <<Value Object>>
        +date fecha
        +str motivo
    }

    class Etiqueta {
        <<Value Object>>
        +str nombre_paciente
        +str codigo_paciente
        +str direccion_entrega
        +date fecha_entrega
        +str numero_identificacion
    }

    class EstadoCalendario {
        <<Enumeration>>
        ACTIVO
        PAUSADO
        COMPLETADO
        CANCELADO
    }

    class EstadoEntrega {
        <<Enumeration>>
        PROGRAMADA
        SIN_ENTREGA
        CANCELADA
        ENTREGADA
    }

    CalendarioEntrega "1" *-- "1..*" Entrega : contiene
    CalendarioEntrega "1" *-- "0..*" DireccionHabitual : gestiona
    CalendarioEntrega "1" *-- "0..*" DiaSinEntrega : registra
    CalendarioEntrega --> AnticipacionMinima : usa
    CalendarioEntrega --> EstadoCalendario : tiene

    Entrega --> DireccionEntrega : tiene
    Entrega --> EstadoEntrega : tiene
    Entrega --> Etiqueta : puede tener

    DireccionHabitual --> DireccionEntrega : encapsula
```

> **Leyenda:**  
> `*--` composición (el hijo no existe sin el padre) · `-->` uso/asociación  
> `<<Value Object>>` inmutable y sin identidad propia · `$` método de fábrica (classmethod)

---

## Reglas de Negocio e Invariantes

### Invariantes del agregado (siempre se cumplen)

- Todo `CalendarioEntrega` pertenece a exactamente un paciente (`paciente_id`).
- Toda `Entrega` pertenece a un único `CalendarioEntrega`.
- Toda `Entrega` siempre posee una `DireccionEntrega`.
- Toda `Entrega` siempre posee un `EstadoEntrega` válido.
- **I-C1** (T17, S17): un calendario cubre **15 o 30 días** (`crear` / `crear_para_contrato` → `DuracionInvalidaError`).
- **I-C2**: `fecha_fin >= fecha_inicio` (`FechasInvalidasError`).
- **I-C3**: un paciente tiene **a lo sumo un calendario activo**; otro sería un calendario solapado (`CalendarioSolapadoError`).

### Reglas de negocio

| Regla | Implementación |
|---|---|
| Cualquier cambio requiere ≥ 2 días de anticipación | `AnticipacionMinima.es_valida()` → `AnticipacionInsuficienteError` |
| Solo se modifican entregas en estado `PROGRAMADA` | `Entrega.es_modificable` → `EntregaNoModificableError` |
| No se puede modificar un calendario inactivo | `_verificar_activo()` → `CalendarioInactivoError` |
| La fecha del cambio debe estar dentro del período | `_verificar_rango()` → `FechaFueraDeRangoError` |
| No puede haber dos direcciones habituales con el mismo nombre | `registrar_direccion_habitual()` → `DireccionHabitualDuplicadaError` |
| A lo sumo una dirección habitual principal (I-C4) | `registrar_direccion_habitual(..., es_principal=True)` desmarca la anterior |
| Fechas dentro del rango 2000-01-01 a 2099-12-31 (I-C2) | `crear()` / `crear_para_contrato()` → `FechasInvalidasError` (400), nunca un desborde |
| Un solo calendario activo por paciente (I-C3) | El dominio lo comprueba y el índice único parcial `uq_calendarios_paciente_activo` lo garantiza en la base |
| La dirección que el paciente no definió es un estado (D6, INC-3) | `DireccionEntrega.pendiente`; el GET la devuelve como `direccion_pendiente` |
| Cancelar calendario cancela todas las entregas `PROGRAMADA` | `cancelar_calendario()` itera y cancela en cascada |
| Agregar un día de reposición se publica (T17) | `agregar_dia_reposicion()` emite `DiaReposicionAgregado` → `dia_reposicion.agregado` |
| Un contrato anulado descarta su calendario (S22) | `descartar()`: estado `DESCARTADO`, idempotente, sin evento; si llega antes que la contratación queda en `contratos_anulados` y la contratación se rechaza con `CONTRATO_ANULADO` |
| "Hoy" del negocio en America/La_Paz (S21) | Puerto `Reloj` (`application/reloj.py`); nunca `date.today()` en la lógica |
| Corte D-1 de las entregas de mañana (S11) | `ConfirmarEntregasDelDiaUseCase` + job `TareaCorteEntregas` → `entregas_del_dia.confirmadas`; antes de la hora de corte recupera el corte de hoy si se perdió |
| Fechas de auditoría (S23) | `fecha_creacion` / `fecha_modificacion` las fija `infrastructure/persistence/auditoria.py`; un cambio en una entrega (también en su `DireccionEntrega`) mueve la fecha del calendario |

---

## Datos de Otros Bounded Contexts (Mockups)

`ms-catering` es **dueño exclusivo** de los datos de BC5 (Calendario, Entrega, DireccionHabitual, DiaSinEntrega).
Los datos que **provienen de otros microservicios** se reciben a través de **interfaces (puertos)** con
implementaciones mock para desarrollo:

| Dato | Origen | Interfaz | Mock actual |
|---|---|---|---|
| `nombre_paciente`, `codigo_paciente`, `numero_identificacion` | **ms-pacientes** (BC1) | `PacienteGateway` | `PacienteGatewayMock`; sin adaptador HTTP hacia ms-pacientes: A4 prohíbe el HTTP síncrono entre servicios y nadie lo llamaba (INC-5, opción A) |
| `plan_nutricional_id` | **ms-plan-nutricional** (BC3) | referenciado por ID (UUID) | campo opcional en `CalendarioEntrega` |

Cuando los microservicios externos estén disponibles, basta reemplazar los mocks por implementaciones HTTP
sin tocar el dominio.

---

## Roles por endpoint (REGLAS-MINIMAS S3, S4, S20)

El rol viaja en el claim `rol` del JWT que emite el API Gateway, y el servicio vuelve a validar el token.
El gateway aplica la misma matriz (`ms-api-gateway/MsApiGateway/matriz-roles.json`) antes de reenviar.
"Propio" significa que, con rol `paciente`, el calendario debe ser del `paciente_id` del token (si no, 403).

| Método y ruta | Roles |
|---|---|
| `POST /calendarios`, `GET /calendarios`, `GET /calendarios/entregas/fecha/{fecha}`, `DELETE /calendarios/{id}` | admin |
| `GET /calendarios/verificar-modificacion` | admin, nutricionista, paciente |
| `GET /calendarios/paciente/{paciente_id}`, `GET /calendarios/{id}`, `.../entregas`, `.../direcciones` | admin, nutricionista, paciente (propio) |
| `PATCH /calendarios/{id}/entregas/{fecha}/direccion`, `.../sin-entrega`, `.../direccion-habitual` | admin, paciente (propio) |
| `POST /calendarios/{id}/direcciones` | admin, paciente (propio) |
| `GET /health` | público (lo consulta Consul) |

---

## Excepciones de Dominio

Todo error responde `{"codigo", "mensaje"}` (S19, `presentation/api/errores.py`). Ninguna entrada del cliente produce un 500.

### Respuestas (S27)

- Todo éxito responde **200 con cuerpo JSON** (nunca 201 ni 204). Crear, cancelar (es lógica),
  los tres `PATCH` de una entrega y registrar una dirección habitual devuelven el calendario
  completo, igual que `GET /calendarios/{id}`.
- Los nombres JSON de HTTP son **camelCase** (`pacienteId`, `fechaInicio`, `direccionInicial`,
  `nuevaDireccion`, `nombreDireccion`, `esPrincipal`, `totalDias`, `direccionesHabituales`…); un
  cuerpo en snake_case se rechaza con 400. Los parámetros de ruta y de query no cambian
  (`/calendarios/verificar-modificacion?fecha_entrega=…&fecha_solicitud=…`). Los eventos de
  integración siguen en snake_case (M7).
- `GET /health` es anónimo y responde 200 o 503 con
  `{"estado": "DISPONIBLE"|"NO_DISPONIBLE", "componentes": [{"nombre": "baseDeDatos", "estado": …}, {"nombre": "broker", "estado": …}]}`
  (H2); el componente `broker` aparece solo si `RABBITMQ_URL` está configurado.
- Las colecciones del calendario salen ordenadas: entregas y días sin entrega por fecha,
  direcciones habituales por fecha de creación.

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
| `DireccionHabitualDuplicadaError` | 409 | `DIRECCION_HABITUAL_DUPLICADA` |
| `CalendarioSolapadoError` (I-C3) | 409 | `CALENDARIO_SOLAPADO` |
| Violación de integridad en la base | 409 | `CONFLICTO_DE_DATOS` |
| Cuerpo mayor que 1 MiB (`MAX_TAMANO_SOLICITUD_BYTES`) / cuerpo que no es JSON | 413 / 415 | `SOLICITUD_DEMASIADO_GRANDE` / `TIPO_DE_CONTENIDO_NO_SOPORTADO` |
| Base de datos inalcanzable | 503 | `SERVICIO_NO_DISPONIBLE` |
| Bug real del servidor | 500 | `ERROR_INTERNO` (mensaje fijo) |

Los códigos y mensajes genéricos (400, 401, 403, 404, 405, 409, 413, 415, 500, 503) son los del
catálogo común de `REGLAS-MINIMAS.md` §2.2 (D2.1), en `presentation/api/errores_genericos.py`.
No hay concurrencia optimista (ninguna columna de versión), así que `CONFLICTO_DE_CONCURRENCIA`
no aplica.

---

## Arquitectura — DDD por Capas

```
src/catering/
├── domain/                        ← Python puro, sin frameworks
│   ├── model/
│   │   ├── calendario_entrega.py  # Aggregate Root
│   │   ├── entrega.py             # Entidad
│   │   ├── direccion_habitual.py  # Entidad
│   │   ├── value_objects.py       # DireccionEntrega, AnticipacionMinima, DiaSinEntrega, Etiqueta
│   │   └── enums.py               # EstadoCalendario, EstadoEntrega
│   ├── exceptions/                # Excepciones de dominio
│   ├── repositories/              # Interfaz CalendarioEntregaRepository
│   ├── services/                  # ValidadorCambioCalendarioService
│   └── gateways/                  # PacienteGateway (interfaz hacia BC1)
├── application/                   ← Orquestación, sin lógica de negocio
│   ├── commands/                  # Dataclasses de comandos
│   ├── queries/                   # Dataclasses de consultas
│   └── use_cases/                 # Un archivo por caso de uso
├── infrastructure/                ← Implementaciones técnicas
│   ├── persistence/               # ORM models, repo mock (activo), repo impl (listo)
│   ├── gateways/                  # PacienteGatewayMock (activo)
│   └── config/                    # Settings (pydantic-settings)
└── presentation/
    └── api/
        ├── routers/               # Endpoints FastAPI
        └── schemas/               # Schemas Pydantic + mappers
```

---

## Cómo Ejecutar

Todo el stack corre en Docker. Un solo comando levanta la base de datos, el caché, aplica las
migraciones y arranca la API:

```bash
docker compose up -d
# → API en http://localhost:8020
# → Swagger en http://localhost:8020/docs
```

No hace falta nada más: `depends_on` se encarga de que la API espere a que la base de datos y el
caché estén sanos, y a que las migraciones terminen correctamente.

### Imagen publicada

La imagen del servicio está publicada en Docker Hub, por lo que el stack puede levantarse sin
compilar nada:

- https://hub.docker.com/r/betonavarro/ms-catering
- `docker pull betonavarro/ms-catering:0.1.1` (versión vigente; `0.1.0` es la entrega anterior, sin la corrección de `guardar()`)

Para reconstruirla y republicarla tras un cambio de código:

```bash
docker build -t betonavarro/ms-catering:0.1.1 .
docker login
docker push betonavarro/ms-catering:0.1.1
```

> El `Dockerfile` excluye el grupo `test` (`--no-group test`) pero no usa `--no-dev` a propósito: `alembic` está declarado en
> `[dependency-groups] dev`, y el servicio `catering_migrate` lo necesita dentro de la imagen.

### Servicios del stack

| Servicio | Imagen | Puerto (host) | Rol |
|---|---|---|---|
| `catering_db` | postgres:15 | 5433 (`CATERING_DB_PORT`) | Base de datos |
| `catering_cache` | redis:7-alpine | 6381 | Caché (infraestructura; la API aún no lo consume) |
| `catering_migrate` | betonavarro/ms-catering:0.1.1 | — | Aplica `alembic upgrade head` y termina |
| `catering_api` | betonavarro/ms-catering:0.1.1 | 8020 | API FastAPI |

> Los nombres llevan el prefijo `catering_` para poder incluir este archivo (`include:`) en el
> `docker-compose.yml` del grupo sin chocar con los servicios de los demás integrantes. La red
> `nurtricenter_net` es la misma que usa `ms-plan-nutricional`, así que ambos microservicios se
> ven entre sí por nombre de servicio.

### Comandos habituales

```bash
# Estado y salud de los servicios
docker compose ps

# Logs
docker compose logs catering_api
docker compose logs catering_migrate

# Inspeccionar la BD
docker compose exec catering_db psql -U postgres -d db_catering

# Detener (agregar -v para borrar también los datos)
docker compose down
```

### Verificación del stack

```bash
# Los servicios deben reportar (healthy)
docker compose ps

# Red: los contenedores deben aparecer conectados
docker network inspect nurtricenter_net

# DNS interno: resolución por nombre de servicio
docker compose exec catering_api getent hosts catering_db catering_cache
```

Guía completa con evidencia: [`VERIFICACION.md`](VERIFICACION.md).

### Desarrollo en el host (sin contenedor de API)

Si prefieres iterar sobre el código con recarga automática, levanta solo la infraestructura y
corre la API con `uv`:

```bash
docker compose up -d catering_db catering_cache
uv sync
uv run alembic upgrade head
uv run fastapi dev main.py
# → http://localhost:8000/docs
```

En este modo la app lee `.env` (ver `.env.example`); el default de `settings.py` ya apunta a
`localhost:5433`, que es el puerto que publica `catering_db`.

### Migraciones de base de datos (Alembic)

El esquema es **versionado con Alembic** (equivalente en Python a EF Migrations). Los modelos ORM
(`infrastructure/persistence/orm_models.py`) son la **fuente de la verdad**.

```bash
uv run alembic upgrade head                                  # aplicar migraciones (recrea el esquema en BD vacía)
uv run alembic revision --autogenerate -m "cambio"           # generar migración tras cambiar un modelo ORM
uv run alembic downgrade -1                                  # revertir la última migración
uv run alembic history                                       # ver historial de versiones
```

> **Respaldo manual:** `bd-ms-catering.sql` se conserva como red de seguridad. Para recrear la BD
> sin Alembic contra un Postgres vacío:
> `docker compose exec -T catering_db psql -U postgres -d db_catering < bd-ms-catering.sql`
> No combines ambos métodos sobre la misma BD (las tablas ya existirían y chocarían).

---

## Pruebas y Cobertura

La suite recoge **tres talleres** del diplomado, con la misma arquitectura que
`ms-plan-nutricional`: pruebas unitarias (`tests/unit/`), de integración
(`tests/integration/`) y de contrato con Pact (`tests/contract/`).

```bash
uv sync                                   # instala dev + test (pytest, pytest-asyncio, pytest-cov, httpx, pact-python)

uv run pytest -q                          # toda la suite
uv run pytest tests/unit -q               # unitarias (no necesitan PostgreSQL)

docker compose up -d catering_db          # integración y contrato necesitan la BD...
uv run alembic upgrade head               # ...con el esquema aplicado
uv run pytest tests/integration -v

# COBERTURA DE LA CAPA UNITARIA — el reporte oficial (umbral: 80 %)
uv run pytest tests/unit --cov --cov-report=term-missing     --cov-report=html:htmlcov-unit --cov-report=xml:coverage-unit.xml

# Cobertura de la suite completa (requiere PostgreSQL levantado)
uv run pytest --cov --cov-report=term-missing --cov-report=html:htmlcov
```

| Alcance | Detalle |
|---|---|
| Capa de Dominio | 104 tests — Value Objects, entidades, invariantes y orden de las guardas del agregado, servicio de anticipación |
| Capa de Aplicación | 41 tests — los 6 casos de uso y los 5 query handlers con **mocks** del repositorio (`AsyncMock(spec=...)`) |
| Presentación (sin I/O) | 28 tests — mapper dominio→Pydantic, tabla excepción→HTTP y composición de la app |
| Infraestructura (sin I/O) | 25 tests — gateways de pacientes, repositorio en memoria y mapeo dominio↔ORM |
| Integración (API + BD) | 30 tests — `httpx.AsyncClient` contra la app real y PostgreSQL, **sin mocks** y sin dejar filas |
| Entorno de pruebas | 11 tests que validan las reglas del propio entorno de integración |
| Contratos (Pact) | 3 interacciones consumer en 1 relación · 1 verificación de provider · 12 tests del guardián |
| **Cobertura de la capa unitaria** | **82 %** de todo el microservicio, sin base de datos — evidencia en `htmlcov-unit/` y `coverage-unit.xml` |
| Cobertura de la suite completa | 98 %, con PostgreSQL levantado |

**Postman.** La colección propia del servicio se retiró (commit `41b6971`, decisión L59 del
plan de adecuación). El flujo de catering contra el sistema levantado lo prueba la colección
común `ms-api-gateway/pruebas/postman/NUR-TRICENTER-Defensa.postman_collection.json`, a
través del gateway.

**Entorno de pruebas asistido por IA.** `.claude/` incluye tres subagentes
(`test-writer`, `integration-test-writer`, `pact-writer`) y tres skills con alcances
que no se solapan; los dos guardianes automáticos
(`tests/integration/test_convenciones_del_entorno.py` y
`tests/contract/test_convenciones_contrato.py`) comprueban sus reglas en cada corrida.

> **Corrección aplicada gracias a la suite.** Las pruebas de integración revelaron que
> **toda modificación** del calendario (HU-26, HU-27, HU-30 y la cancelación) respondía 500
> (`MissingGreenlet`): `guardar()` releía el agregado sin sus colecciones. Se corrigió en
> `calendario_repository_impl.py` y `orm_models.py`, y se publica en la imagen
> `betonavarro/ms-catering:0.1.1` (la `0.1.0` es anterior a la corrección). Detalle y demás hallazgos en
> [`tests/README.md`](tests/README.md) §8.

Ver **[tests/README.md](tests/README.md)** para el detalle completo.

---

## Estado Actual

| Componente | Estado |
|---|---|
| Capa de Dominio (AR, Entidades, VOs, Excepciones) | Completo |
| Capa de Aplicación (casos de uso, queries) | Completo |
| API REST (FastAPI, endpoints, schemas) | Completo |
| Persistencia | PostgreSQL 16 vía SQLAlchemy async (activo) |
| Gateway Pacientes | `PacienteGatewayMock` (desarrollo, aún no cableado en los casos de uso); sin adaptador HTTP hacia ms-pacientes: A4 prohíbe el HTTP síncrono entre servicios y nadie lo llamaba (INC-5, opción A) |
| Pruebas unitarias | 198 tests · `pytest` + `unittest.mock` · **82 % de cobertura**, umbral `fail_under = 80` |
| Pruebas de integración | 84 tests sobre `/calendarios` (API + PostgreSQL reales, sin dejar datos) · suite completa 98 % |
| Pruebas de contrato | Pact v3: `app-paciente` → este servicio (verificado) |
| Entorno de pruebas para IA | 3 subagentes + 3 skills + 2 guardianes automáticos (11 + 12 tests) |
| Base de datos | Esquema versionado con **Alembic** (`migrations/`) · `bd-ms-catering.sql` se conserva como respaldo |
