---
name: integration-testing-catering
description: Convenciones de pruebas de integración de ms-catering — cliente httpx sobre la app FastAPI real, aislamiento por transacción reversible sobre PostgreSQL, fechas 2099/2020 por la regla de 2 días, mapeo de errores de dominio a HTTP (S27: 400 para recurso inexistente, 200 con el calendario, camelCase). Úsala al escribir, revisar o depurar cualquier test de tests/integration/.
---

# Convenciones de pruebas de integración — ms-catering

Complemento de `testing-catering` (unitarias). Aquí solo `tests/integration/`.

## 1. Qué es

```
HTTP → router → caso de uso → repositorio SQLAlchemy → PostgreSQL → HTTP
```

Sin dobles. Prueba lo que un mock oculta: la carga y escritura completa del
agregado (mapeo ORM), la traducción de errores a `(status, tipo)` y el
`commit`/`rollback`. Nunca repitas una regla de negocio ya cubierta en unitarias.

## 2. El aislamiento

Se usa `db_catering`, la de desarrollo, **sin ensuciarla**:

```python
conexion = await motor_test.connect()
transaccion = await conexion.begin()                  # 1. transacción externa
fabrica_sesion = async_sessionmaker(
    bind=conexion,
    join_transaction_mode="create_savepoint",         # 2. commit() = liberar SAVEPOINT
    expire_on_commit=False,
)
app.dependency_overrides[get_db_session] = _sesion_de_test
...
await transaccion.rollback()                          # 3. se deshace todo
```

- Las peticiones de un test se ven entre sí.
- Una petición fallida revierte solo su SAVEPOINT.
- **Ningún test asume la base vacía**: pertenencia y `uuid4()` por test.

> Prohibido `TRUNCATE`, `DELETE`, `DROP`, bases aparte o commits con otro motor.

## 3. Fechas — propio de catering

El router usa `Reloj.hoy_negocio()` (America/La_Paz) como fecha de solicitud; los tests pueden sobrescribir `_get_reloj`. Por eso:

- calendarios en **2099** → siempre hay ≥ 2 días de anticipación;
- calendarios en **2020** → `ANTICIPACION_INSUFICIENTE` garantizado;
- **2026** solo en `verificar-modificacion`, con el reloj fijado por `_get_reloj` (la fecha de solicitud la pone el servidor, INC-20).

El guardián rechaza cualquier otro año.

## 4. Patrón

```python
async def test_marcar_dos_veces_sin_entrega_el_mismo_dia_devuelve_409(cliente):
    # Arrange
    calendario_id = await _crear_calendario(cliente)
    await cliente.patch(f"/calendarios/{calendario_id}/entregas/2099-01-05/sin-entrega", json={})

    # Act
    respuesta = await cliente.patch(f"/calendarios/{calendario_id}/entregas/2099-01-05/sin-entrega", json={})

    # Assert
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "ENTREGA_NO_MODIFICABLE"
    calendario = (await cliente.get(f"/calendarios/{calendario_id}")).json()
    assert entrega_del(calendario, "2099-01-05")["estado"] == "SIN_ENTREGA"
```

Helpers: `cuerpo_calendario()`, `entrega_del()`, `DIRECCION_TRABAJO` (en
`test_calendarios_api_flujo_correcto.py`) y `_crear_calendario()` (en el de errores).

## 5. Mapa de errores a HTTP

Cuerpo de error único (S19): `{"codigo", "mensaje"}`.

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

## 6. Comandos

```powershell
docker compose up -d catering_db
uv run alembic upgrade head
uv run pytest tests/integration -v
uv run pytest tests/integration/test_convenciones_del_entorno.py -v   # guardián, sin Docker
```

Puerto 5433 reservado por Windows → `$env:CATERING_DB_PORT="55433"` y
`$env:TEST_DATABASE_URL="postgresql+asyncpg://postgres:password@localhost:55433/db_catering"`.

Conteo antes/después (debe coincidir):

```powershell
docker compose exec catering_db psql -U postgres -d db_catering -t -c "SELECT count(*) FROM calendarios_entrega;"
```

## 7. Postman

La colección propia del servicio se retiró en P8d (decisión L59). Si cambias un endpoint,
actualiza las peticiones de catering de
`ms-api-gateway/pruebas/postman/NUR-TRICENTER-Defensa.postman_collection.json`.

## 8. Errores frecuentes

- Meter un mock · asumir la base vacía · `TRUNCATE` "para limpiar".
- Verificar solo el status y no el `codigo`.
- Olvidar el token: la autenticación está activada por defecto; la fixture `cliente` manda un token de admin y `emitir_token(rol, **claims)` arma otros (paciente con `paciente_id`).
- Olvidar que las escrituras responden 200 con el calendario (A5) y los nombres JSON van en camelCase.
- Fechas cercanas a hoy: el test caducará.
- BD levantada pero sin migrar: todo se omite; corre Alembic.
