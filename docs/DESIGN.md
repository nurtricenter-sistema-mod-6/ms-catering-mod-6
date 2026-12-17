# ms-catering — Diseño

BC4 (Catering — calendario de entrega) · Python 3.12, FastAPI, SQLAlchemy async, aio-pika, PostgreSQL 15, uv · puerto host 8020 (contenedor 8000).

> Numeración del sistema: BC1 pacientes y evaluación, BC2 plan nutricional, BC3 contratos y facturación, BC4 catering, BC5 producción, BC6 logística (K1).

## Índice

1. [Propósito](#1-propósito)
2. [Ubicación en el sistema](#2-ubicación-en-el-sistema)
3. [Lenguaje ubicuo](#3-lenguaje-ubicuo)
4. [Historias de usuario / casos de uso](#4-historias-de-usuario--casos-de-uso)
5. [Modelo de dominio](#5-modelo-de-dominio)
6. [Invariantes](#6-invariantes)
7. [Máquinas de estado](#7-máquinas-de-estado)
8. [Eventos de dominio y políticas](#8-eventos-de-dominio-y-políticas)
9. [Integración con otros contextos](#9-integración-con-otros-contextos)
10. [Diseño CQRS](#10-diseño-cqrs)
11. [API REST](#11-api-rest)
12. [Flujos principales](#12-flujos-principales)
13. [Catálogo de errores](#13-catálogo-de-errores)
14. [Persistencia](#14-persistencia)
15. [Plan de pruebas](#15-plan-de-pruebas)
16. [Trazabilidad](#16-trazabilidad)
17. [Guía de ejecución](#17-guía-de-ejecución)
18. [Decisiones de diseño](#18-decisiones-de-diseño)
19. [Desviaciones conocidas](#19-desviaciones-conocidas)
20. [Fuera de alcance](#20-fuera-de-alcance)
21. [Integración del Módulo 5](#21-integración-del-módulo-5)

---

## 1. Propósito

ms-catering administra el **Calendario de entrega** de cada paciente: el período contratado (15 o 30 días), una **Entrega** por día, las direcciones donde el paciente quiere recibir su alimentación y los cambios que puede pedir con al menos 2 días de anticipación. Además:

- responde a la saga de contratación de catering de ms-contratos (`calendario.creado` / `calendario.rechazado`);
- en la víspera de cada entrega publica el **corte D-1** (`entregas_del_dia.confirmadas`) para que producción prepare el día;
- repone un día al final del período cuando una incidencia de logística es imputable a la empresa.

No emite facturas, no produce alimentos ni arma rutas: eso es de BC3, BC5 y BC6.

## 2. Ubicación en el sistema

| Aspecto | Valor |
|---|---|
| Contexto | BC4 — Catering (calendario de entrega) |
| Rol en el context map | Productor de `calendario.*`, `direccion_entrega.cambiada`, `dia_sin_entrega.marcado`, `dia_reposicion.agregado` y `entregas_del_dia.confirmadas`; consumidor de eventos de contratos, plan nutricional y logística |
| Upstream (de quien consume) | BC3 contratos (`servicio.contratado`, `contrato.*`), BC2 plan nutricional (`plan_nutricional.*`), BC6 logística (`incidencia_entrega.registrada`) |
| Downstream (quién lo consume) | BC3 contratos (saga), BC5 producción (corte D-1, dirección), BC6 logística (cancelación); la app del paciente consume su API por el gateway |
| Ruta del gateway | `/catering/**`; el gateway quita el prefijo |
| Nombre en Consul (H1) | `ms-catering` (`SERVICIO_NOMBRE`) |
| Puertos | 8020 en el host, 8000 en el contenedor |

## 3. Lenguaje ubicuo

| Término | Significado en el código |
|---|---|
| Calendario de entrega | Agregado raíz `CalendarioEntrega`: período, entregas, direcciones habituales y días sin entrega de un paciente |
| Entrega | Una por día del período, con su dirección y estado (`Entrega`) |
| Dirección habitual | Dirección con nombre que el paciente registra y puede asignar a un día (`DireccionHabitual`) |
| Día sin entrega | Día que el paciente decide no recibir (`DiaSinEntrega`, entrega en `SIN_ENTREGA`) |
| Día de reposición | Entrega agregada al final del período por una incidencia imputable a la empresa |
| Anticipación mínima | 2 días entre la fecha de solicitud (hoy en La Paz) y la entrega que se modifica |
| Corte D-1 | Confirmación en la víspera de las entregas de mañana para producción |
| Dirección pendiente | Estado explícito de una dirección que el paciente nunca definió (D6) |
| Plan nutricional vigente | Plan del paciente recordado localmente para vincularlo al calendario |

## 4. Historias de usuario / casos de uso

| # | Historia | Quién | Caso de uso | Endpoint o disparador |
|---|---|---|---|---|
| H1 | Crear el calendario de un paciente | admin | `CrearCalendarioUseCase` | `POST /calendarios` |
| H2 | Crear el calendario de un contrato (saga) | sistema | `servicio_contratado` | evento `servicio.contratado` |
| H3 | Cambiar la dirección de un día | paciente, admin | `CambiarDireccionEntregaUseCase` | `PATCH /calendarios/{id}/entregas/{fecha}/direccion` |
| H4 | Marcar un día sin entrega | paciente, admin | `MarcarDiaSinEntregaUseCase` | `PATCH .../entregas/{fecha}/sin-entrega` |
| H5 | Registrar una dirección habitual | paciente, admin | `RegistrarDireccionHabitualUseCase` | `POST /calendarios/{id}/direcciones` |
| H6 | Asignar una dirección habitual a un día | paciente, admin | `AsignarDireccionHabitualADiaUseCase` | `PATCH .../entregas/{fecha}/direccion-habitual` |
| H7 | Cancelar un calendario | admin | `CancelarCalendarioUseCase` | `DELETE /calendarios/{id}` |
| H8 | Consultar el calendario, sus entregas y direcciones | paciente (propio), nutricionista, admin | handlers de `queries.py` | `GET` |
| H9 | Confirmar las entregas de mañana para producción | sistema | `ConfirmarEntregasDelDiaUseCase` | `TareaCorteEntregas` |
| H10 | Reponer un día por una entrega fallida de la empresa | sistema | `incidencia_entrega_registrada` | evento `incidencia_entrega.registrada` |
| H11 | Cancelar, completar o descartar el calendario según el contrato | sistema | `cancelar_calendario`, `completar_calendario`, `contrato_anulado` | eventos `contrato.*` |
| H12 | Vincular o desvincular el plan nutricional | sistema | `plan_nutricional_creado`, `desvincular_plan` | eventos `plan_nutricional.*` |

## 5. Modelo de dominio

El dominio es Python puro (`src/catering/domain/`): no importa ORM, web ni broker (A1). Un solo agregado, **`CalendarioEntrega`**, que se carga y se guarda completo.

```mermaid
classDiagram
    class CalendarioEntrega {
        id, paciente_id
        fecha_inicio, fecha_fin
        estado: EstadoCalendario
        plan_nutricional_id?, contrato_id?
        fecha_creacion, fecha_modificacion
        crear() crear_para_contrato()
        cambiar_direccion_entrega()
        marcar_dia_sin_entrega()
        asignar_direccion_habitual_a_dia()
        registrar_direccion_habitual()
        vincular/desvincular_plan_nutricional()
        agregar_dia_reposicion()
        completar_calendario() cancelar_calendario() descartar()
    }
    class Entrega {
        id, fecha, estado: EstadoEntrega
        direccion: DireccionEntrega
        plan_nutricional_id?
    }
    class DireccionHabitual {
        id, nombre, es_principal
        direccion: DireccionEntrega
    }
    class DiaSinEntrega { fecha, motivo? }
    class DireccionEntrega { direccion, referencia?, zona?, latitud?, longitud?, pendiente }
    CalendarioEntrega "1" *-- "1..*" Entrega
    CalendarioEntrega "1" *-- "0..*" DireccionHabitual
    CalendarioEntrega "1" *-- "0..*" DiaSinEntrega
    Entrega --> DireccionEntrega
    DireccionHabitual --> DireccionEntrega
```

| Elemento | Tipo | Archivo | Notas |
|---|---|---|---|
| `CalendarioEntrega` | Agregado raíz | `domain/model/calendario_entrega.py` | Sin setters públicos: los cambios pasan por métodos de dominio. El constructor rehidrata y **no valida**; las reglas de creación viven en `crear` / `crear_para_contrato` |
| `Entrega` | Entidad (dataclass) | `domain/model/entrega.py` | `es_modificable` ⇔ `PROGRAMADA`. Tiene un campo `etiqueta` (`Etiqueta`) que ningún flujo llena ni persiste al leer (ver §19) |
| `DireccionHabitual` | Entidad | `domain/model/direccion_habitual.py` | `desmarcar_principal()` (I-C4) |
| `DireccionEntrega` | VO inmutable | `domain/model/value_objects.py` | Rechaza una dirección vacía con `ValueError`; `pendiente_de_definir()` crea la dirección «Por definir» con `pendiente=True` |
| `DiaSinEntrega` | VO | `domain/model/value_objects.py` | `fecha` y `motivo` opcional |
| `AnticipacionMinima` | VO | `domain/model/value_objects.py` | `DIAS_REQUERIDOS = 2` |
| `Etiqueta` | VO | `domain/model/value_objects.py` | Datos de la etiqueta del paquete (ver §19) |
| `EntregasDelDiaConfirmadas`, `EntregaConfirmada` | VO de lectura | `domain/model/corte.py` | `armar()` construye el corte D-1; no es un agregado |
| `CalendarioRechazado` | Registro de la saga | `domain/model/eventos.py` | No es evento del agregado: el calendario no llegó a existir |
| `ValidadorCambioCalendarioService` | Servicio de dominio | `domain/services/catering_services.py` | `puede_modificar` y `dias_restantes_para_modificar` |
| `CalendarioEntregaRepository` | Puerto (ABC) | `domain/repositories/calendario_repository.py` | Agregado, corte, saga y plan recordado |

## 6. Invariantes

| Código | Regla | RN del caso | Dónde se hace cumplir |
|---|---|---|---|
| I-C1 | Un calendario cubre **15 o 30 días**, extremos incluidos (`DURACIONES_PERMITIDAS`) → `DURACION_INVALIDA` | RN-01b | `CalendarioEntrega.crear` / `crear_para_contrato` |
| I-C2 | Las fechas están entre 2000-01-01 y 2099-12-31 y `fecha_fin >= fecha_inicio` → `FECHA_FUERA_DEL_RANGO_ADMITIDO`, `FECHAS_INVALIDAS`. En `crear_para_contrato` la duración se valida antes que las fechas | — | `CalendarioEntrega.crear`, `_verificar_rango_del_dominio`; CHECK `ck_calendarios_fechas` |
| I-C3 | Un solo calendario `ACTIVO` por paciente → `CALENDARIO_SOLAPADO` | — | `CalendarioEntrega.crear`; índice único parcial `uq_calendarios_paciente_activo` |
| I-C4 | Una sola dirección habitual principal: registrar otra principal desmarca la anterior | — | `registrar_direccion_habitual` |
| — | Nombre de dirección habitual único en el calendario (comparación exacta, distingue mayúsculas) → `DIRECCION_HABITUAL_DUPLICADA` | — | `registrar_direccion_habitual`; `uq_direcciones_calendario_nombre` |
| — | **Anticipación mínima: 2 días** entre `fecha_solicitud` (hoy en La Paz) y la fecha de entrega → `ANTICIPACION_INSUFICIENTE` | RN de cambios con 2 días | `_verificar_anticipacion` |
| — | Orden de guardas al modificar un día: calendario `ACTIVO` → fecha en el período (`FECHA_FUERA_DE_RANGO`) → anticipación → la entrega existe (`ENTREGA_NO_ENCONTRADA`) → entrega `PROGRAMADA` | — | `cambiar_direccion_entrega`, `marcar_dia_sin_entrega`, `asignar_direccion_habitual_a_dia` |
| — | Solo una entrega `PROGRAMADA` es modificable → `ENTREGA_NO_MODIFICABLE` | — | `Entrega.es_modificable` |
| — | Un UUID nulo no identifica a nadie → `ID_INVALIDO` (D6) | — | `CalendarioEntrega._verificar_id` |
| — | La cancelación solo cancela en cascada las entregas `PROGRAMADA` (respeta `SIN_ENTREGA` y `ENTREGADA`) | — | `cancelar_calendario`, `descartar` |
| HU-28 | `cancelar_calendario(fecha_solicitud)` respeta la anticipación de 2 días (R-5): solo cancela las entregas con `fecha - fecha_solicitud >= 2`; hoy y mañana siguen `PROGRAMADA` y se entregan, porque el corte D-1 ya pudo enviarlas a producción. `descartar` (saga) no aplica la regla: el contrato nunca llegó a confirmarse | — | `cancelar_calendario` |
| — | Un calendario no activo no admite cambios → `CALENDARIO_INACTIVO` | — | `_verificar_activo` |
| — | Desvincular un plan que no es el vinculado (evento tardío) no hace nada | — | `desvincular_plan_nutricional` |
| — | La dirección que nadie definió es `pendiente=True`, nunca un dato inventado (D6) | — | `DireccionEntrega.pendiente_de_definir` |

Los códigos de error son únicos por caso (un código, un caso) y viven en `domain/exceptions/catering_exceptions.py`.

## 7. Máquinas de estado

### Calendario (`EstadoCalendario`)

```mermaid
stateDiagram-v2
    [*] --> ACTIVO : crear / crear_para_contrato
    ACTIVO --> COMPLETADO : completar_calendario (contrato.completado)
    ACTIVO --> CANCELADO : cancelar_calendario (DELETE o contrato.cancelado)
    ACTIVO --> DESCARTADO : descartar (contrato.anulado)
    PAUSADO --> PAUSADO : sin método de dominio
```

- `COMPLETADO`, `CANCELADO` y `DESCARTADO` son terminales. `descartar()` sobre un calendario ya `DESCARTADO` es idempotente.
- `PAUSADO` existe en el enum y en el CHECK de la base, pero ningún método de dominio lo produce: solo llegaría por rehidratación.

### Entrega (`EstadoEntrega`)

```mermaid
stateDiagram-v2
    [*] --> PROGRAMADA
    PROGRAMADA --> SIN_ENTREGA : marcar_dia_sin_entrega
    PROGRAMADA --> CANCELADA : cancelar_calendario (desde hoy + 2) / descartar
    PROGRAMADA --> ENTREGADA : Entrega.registrar_entrega (sin llamador en el servicio)
```

`registrar_entrega()` existe en la entidad pero ningún caso de uso ni evento consumido lo invoca (ver §19).

## 8. Eventos de dominio y políticas

Los eventos de dominio (`domain/model/eventos.py`) son `dataclass` inmutables con `ocurrido_en` en UTC. Los emite el agregado y `extraer_eventos()` los entrega al repositorio, que los escribe en el outbox al guardar (M4).

| Evento de dominio | Lo emite | Mensaje de integración |
|---|---|---|
| `CalendarioEntregaCreado` | `crear` (y `crear_para_contrato`) | `calendario.creado` |
| `DireccionEntregaCambiada` | `cambiar_direccion_entrega`, `asignar_direccion_habitual_a_dia` (`origen` = `MANUAL` o `DIRECCION_HABITUAL`) | `direccion_entrega.cambiada` |
| `DiaSinEntregaMarcado` | `marcar_dia_sin_entrega` | `dia_sin_entrega.marcado` |
| `DiaReposicionAgregado` | `agregar_dia_reposicion` | `dia_reposicion.agregado` |
| `CalendarioEntregaCancelado` | `cancelar_calendario` | `calendario.cancelado` |
| `CalendarioEntregaCompletado` | `completar_calendario` | `calendario.completado` |
| (sin evento de dominio) `CalendarioRechazado` | el manejador de `servicio.contratado` | `calendario.rechazado` |
| (sin agregado) `EntregasDelDiaConfirmadas` | el job del corte D-1 | `entregas_del_dia.confirmadas` |

`descartar()` no emite evento: `contrato.anulado` ya avisa a los demás servicios.

**Políticas (reacciones a eventos de otros BC)**: ver la tabla de §9.

## 9. Integración con otros contextos

El catálogo de eventos de integración del sistema (§5, y §5.1 para la saga de contratación y el corte D-1) manda sobre los contratos (G1, G2). Aquí se describe lo que hace este servicio con cada evento.

### Eventos publicados

Traductor único: `infrastructure/messaging/eventos_integracion.py` (`a_mensaje`, `rechazo_a_mensaje`, `corte_a_mensaje`). El estilo del payload es **snake_case**, sin sobre y con `ocurrido_en` en UTC (M7); los instantes se guardan como `timestamptz`.

| Routing key | Origen | Notas del servicio |
|---|---|---|
| `calendario.creado` | `CalendarioEntregaCreado` | Lleva `contrato_id` (null si lo creó un admin por REST) y `direccion_pendiente` |
| `calendario.rechazado` | `servicio_contratado` | `motivo_codigo` = código del error de dominio; el texto de `FECHA_INICIO_ILEGIBLE` no cambia: lo leen otros servicios |
| `direccion_entrega.cambiada` | `DireccionEntregaCambiada` | `nombre_direccion_habitual` es opcional: solo viaja con `origen = DIRECCION_HABITUAL` |
| `dia_sin_entrega.marcado` | `DiaSinEntregaMarcado` | Informativo (M8) |
| `dia_reposicion.agregado` | `DiaReposicionAgregado` | Informativo (M8): auditoría; la fecha nueva ya viaja en el corte D-1 |
| `calendario.cancelado` | `CalendarioEntregaCancelado` | `fechas_canceladas` = solo las fechas desde hoy + 2 días (R-5); hoy y mañana se entregan igual |
| `calendario.completado` | `CalendarioEntregaCompletado` | Informativo (M8) |
| `entregas_del_dia.confirmadas` | `TareaCorteEntregas` | Un mensaje por fecha; una fecha sin entregas registra el corte pero **no publica** |

### Eventos consumidos

Los manejadores están en `infrastructure/messaging/manejadores.py` (`REACCIONES`), cada uno contra el puerto del repositorio y dentro de la transacción del mensaje. Los eventos de contrato solo rigen el calendario si `tipoServicio` / `tipo_servicio` es `CATERING`.

| Routing key | Manejador | Efecto |
|---|---|---|
| `servicio.contratado` | `servicio_contratado` | Idempotente por `contrato_id`. Crea el calendario con la dirección pendiente y el plan recordado; responde `calendario.creado` o `calendario.rechazado` (`DURACION_INVALIDA`, `FECHAS_INVALIDAS`, `FECHA_FUERA_DEL_RANGO_ADMITIDO`, `FECHA_INICIO_ILEGIBLE`, `CALENDARIO_SOLAPADO`, `CONTRATO_ANULADO`). La duración debe ser un entero JSON (`type(x) is int`) |
| `contrato.anulado` | `contrato_anulado` | Descarta el calendario del contrato (`DESCARTADO`). Si llegó antes que la contratación, lo registra en `contratos_anulados` y la contratación posterior se rechaza. Sobre un calendario `CANCELADO` o `COMPLETADO` no hace nada |
| `contrato.cancelado` | `cancelar_calendario` | Cancela el calendario activo del paciente desde hoy + 2 días. El «hoy» es el del `Reloj` al procesar el mensaje, no `fechaCancelacion`: si el mensaje llega tarde, solo se cancelan fechas cuyo corte D-1 todavía no ocurrió |
| `contrato.completado` | `completar_calendario` | Completa el calendario activo del paciente |
| `plan_nutricional.creado` | `plan_nutricional_creado` | Recuerda el plan del paciente (`planes_nutricionales_conocidos`) y lo vincula al calendario activo y a sus entregas `PROGRAMADA` |
| `plan_nutricional.cancelado`, `plan_nutricional.finalizado` | `desvincular_plan` | Olvida el plan y lo desvincula; el calendario sigue activo (lo rige el contrato) |
| `incidencia_entrega.registrada` | `incidencia_entrega_registrada` | Solo si `motivo` ∈ `MOTIVOS_IMPUTABLES_A_LA_EMPRESA` (hoy `PAQUETE_DANADO`): agrega un día de reposición. Otro motivo no hace nada |

### Idempotencia, tolerancia de estilos y réplicas

- **Inbox (M5)**: tabla `eventos_procesados` por `message_id`; el efecto y la fila del inbox se guardan en una sola transacción (§21).
- Los manejadores son además idempotentes (M6): `servicio.contratado` por `contrato_id`, `descartar()` repetido, anulación registrada con `ON CONFLICT DO NOTHING`.
- **M7**: el consumidor lee camelCase y snake_case con `campo(payload, "pacienteId", "paciente_id")`.
- **Réplicas locales**: `planes_nutricionales_conocidos` (plan vigente por paciente, porque contratos exige el plan antes de contratar catering) y `contratos_anulados`.
- No hay llamadas HTTP a otros servicios en tiempo de ejecución (A4).
- **Correlación (H3)**: el consumidor toma la propiedad AMQP `correlation_id` del mensaje (si falta o no cumple `^[A-Za-z0-9._-]{1,64}$`, el `message_id` efectivo) como contexto del manejador; los eventos que este escribe en el outbox lo heredan (§21).

## 10. Diseño CQRS

CQRS ligero: comandos y consultas son `dataclass` inmutables y cada uno tiene su clase de caso de uso. Las consultas **no** están separadas en un `Infrastructure/Queries`: leen por el mismo puerto de repositorio.

| Tipo | Elementos | Dónde |
|---|---|---|
| Comandos | `CrearCalendarioCommand`, `CambiarDireccionEntregaCommand`, `MarcarDiaSinEntregaCommand`, `RegistrarDireccionHabitualCommand`, `AsignarDireccionHabitualADiaCommand`, `CancelarCalendarioCommand` | `application/commands/commands.py` |
| Casos de uso | `CrearCalendarioUseCase`, `CambiarDireccionEntregaUseCase`, `MarcarDiaSinEntregaUseCase`, `RegistrarDireccionHabitualUseCase`, `AsignarDireccionHabitualADiaUseCase`, `CancelarCalendarioUseCase`, `ConfirmarEntregasDelDiaUseCase` | `application/use_cases/` |
| Consultas | `ObtenerCalendarioPorIdQuery`, `ObtenerCalendarioPacienteQuery`, `ListarCalendariosActivosQuery`, `ObtenerEntregasDeFechaQuery`, `VerificarPuedeModificarQuery` | `application/queries/queries.py` |
| Handlers de consulta | `ObtenerCalendarioPorIdHandler`, `ObtenerCalendarioPacienteHandler`, `ListarCalendariosActivosHandler`, `ObtenerEntregasDeFechaHandler`, `VerificarPuedeModificarHandler` | `application/use_cases/queries.py` |
| Reloj | puerto `Reloj` (`hoy_negocio()`), implementación `RelojSistema` | `application/reloj.py`, `infrastructure/reloj.py` |

Forma canónica de un caso de uso de modificación: `obtener_por_id` → si es `None`, `CalendarioNoEncontradoError` → método de dominio → `guardar`. Application no usa el ORM (A2). Los routers tipan el **puerto** `CalendarioEntregaRepository`, no la implementación (hay un test que lo vigila).

## 11. API REST

Autenticación por defecto (S2/S8): todo el router de calendarios exige JWT; solo `/health` es anónimo. El token lo emite el gateway; el servicio lo vuelve a validar (HS256, `iss`, `aud`, `sub` y `exp` obligatorios). Roles en el claim `rol`: debe ser un **texto** (una lista u objeto → 403). Pertenencia (S4): con rol `paciente`, el claim `paciente_id` debe coincidir con el del calendario; sin el claim, o con uno mal formado, 403. Admin y nutricionista no tienen restricción de pertenencia.

Roles base del router: lectura (`GET`) = `admin`, `paciente`, `nutricionista`; escritura (`POST`, `PATCH`, `DELETE`) = `admin`, `paciente`. Los endpoints marcados «admin» añaden una segunda dependencia que exige `admin` en lectura y escritura.

Toda escritura responde **200 con el calendario completo** tal como lo devuelve su GET (A5). Cuerpos y respuestas en **camelCase**.

| Método | Ruta | Roles | Éxito (200) | Errores propios |
|---|---|---|---|---|
| POST | `/calendarios` | admin | `CalendarioResponse` | `DURACION_INVALIDA`, `FECHAS_INVALIDAS`, `FECHA_FUERA_DEL_RANGO_ADMITIDO`, `CALENDARIO_SOLAPADO` (409), `ID_INVALIDO` |
| GET | `/calendarios` | admin | lista de calendarios activos | — |
| GET | `/calendarios/entregas/fecha/{fecha}` | admin | calendarios con entregas `PROGRAMADA` esa fecha | — |
| GET | `/calendarios/verificar-modificacion?fechaEntrega` | admin, paciente, nutricionista | `{puedeModificar, diasFaltantes}` | — |
| GET | `/calendarios/paciente/{pacienteId}` | admin, paciente (propio), nutricionista | `CalendarioResponse` | `PACIENTE_SIN_CALENDARIO_ACTIVO` (400), `ACCESO_DENEGADO` |
| GET | `/calendarios/{calendarioId}` | admin, paciente (propio), nutricionista | `CalendarioResponse` | `CALENDARIO_NO_ENCONTRADO` (400), `ACCESO_DENEGADO` |
| DELETE | `/calendarios/{calendarioId}` | admin | calendario en estado `CANCELADO` (cancelación lógica) | `CALENDARIO_INACTIVO` (409), `CALENDARIO_NO_ENCONTRADO` |
| GET | `/calendarios/{calendarioId}/entregas` | admin, paciente (propio), nutricionista | lista de `EntregaResponse` | `CALENDARIO_NO_ENCONTRADO` |
| PATCH | `/calendarios/{calendarioId}/entregas/{fecha}/direccion` | admin, paciente (propio) | `CalendarioResponse` | `ANTICIPACION_INSUFICIENTE`, `FECHA_FUERA_DE_RANGO`, `ENTREGA_NO_ENCONTRADA`, `ENTREGA_NO_MODIFICABLE` (409), `CALENDARIO_INACTIVO` (409) |
| PATCH | `/calendarios/{calendarioId}/entregas/{fecha}/sin-entrega` | admin, paciente (propio) | `CalendarioResponse` | los mismos |
| PATCH | `/calendarios/{calendarioId}/entregas/{fecha}/direccion-habitual` | admin, paciente (propio) | `CalendarioResponse` | los mismos y `DIRECCION_HABITUAL_NO_ENCONTRADA` (400) |
| POST | `/calendarios/{calendarioId}/direcciones` | admin, paciente (propio) | `CalendarioResponse` | `DIRECCION_HABITUAL_DUPLICADA` (409), `CALENDARIO_NO_ENCONTRADO` |
| GET | `/calendarios/{calendarioId}/direcciones` | admin, paciente (propio), nutricionista | lista de `DireccionHabitualResponse` | `CALENDARIO_NO_ENCONTRADO` |
| GET | `/health` | anónimo | formato único H2 | — |

Notas:

- `fechaEntrega` de `/verificar-modificacion` es un parámetro de consulta en camelCase, como los campos JSON (D2.1: el `{campo}` de los errores es el nombre del campo o parámetro en camelCase). `fecha_entrega` se rechaza con 400 `SOLICITUD_INVALIDA` (INC-4).
- La `fecha_solicitud` de las modificaciones y de `/verificar-modificacion` **no la manda el cliente**: sale de `Reloj.hoy_negocio()` (La Paz) inyectado en el router (D7). Si el cliente la envía en la query, se ignora: la consulta y el PATCH responden igual sobre la regla de 2 días.
- La pertenencia de las modificaciones se comprueba antes del comando (`_exigir_pertenencia`); el orden de `_cargar_calendario` es: token de paciente sin `paciente_id` válido → 403; calendario inexistente → 400 `CALENDARIO_NO_ENCONTRADO`; calendario de otro paciente → 403.
- Los cuerpos: `CrearCalendarioRequest {pacienteId, fechaInicio, fechaFin, direccionInicial{direccion, referencia?, zona?}, planNutricionalId?}`, `CambiarDireccionRequest {nuevaDireccion}`, `MarcarSinEntregaRequest {motivo?}`, `AsignarDireccionHabitualRequest {nombreDireccion}`, `RegistrarDireccionHabitualRequest {nombre, direccion, esPrincipal}` (`presentation/api/schemas/schemas.py`). `ModeloEntrada` solo acepta nombres camelCase.
- Respuestas: `CalendarioResponse` incluye `contratoId`, `totalDias`, `planNutricionalId`, `entregas[]` (con `direccionPendiente`, `tieneEtiqueta`), `direccionesHabituales[]`, `fechaCreacion` y `fechaModificacion` (UTC-4, `-04:00`).
- `redirect_slashes=False`: `/calendarios/` responde 404 JSON y no una redirección 307.
- Límites antes del endpoint (`limites.py`): cuerpo de más de **1 MiB** (`MAX_TAMANO_SOLICITUD_BYTES = 1048576`) → 413; cuerpo que no es `application/json` ni `+json` → 415.
- **`X-Correlation-Id` (H3, `presentation/api/correlacion.py`)**: middleware ASGI más externo (se registra el último). Acepta la cabecera si cumple `^[A-Za-z0-9._-]{1,64}$`; si falta o no cumple genera `uuid4().hex` (nunca rechaza). El id es el contexto de la petición (`infrastructure/correlacion.py`) y vuelve en **toda** respuesta, incluidos 401/403/404/413/415. Un 500 no controlado lo respondería `ServerErrorMiddleware`, por fuera del middleware: por eso el middleware envía él mismo el 500 genérico `ERROR_INTERNO` con la cabecera y vuelve a lanzar la excepción para que el manejador residual la registre.

### `/health` (H2)

`GET /health` responde 200 o 503 con `{"estado": "DISPONIBLE"|"NO_DISPONIBLE", "componentes": [{"nombre", "estado"}]}`. Componentes: `baseDeDatos` (`SELECT 1` con la sesión de los endpoints) y `broker` (abre y cierra una conexión, timeout 3 s), este solo si `RABBITMQ_URL` está configurado. Sin descripciones ni excepciones: el motivo va al log.

## 12. Flujos principales

### Saga de contratación de catering

```mermaid
sequenceDiagram
    participant C as ms-contratos (BC3)
    participant B as RabbitMQ
    participant K as ms-catering (consumidor)
    participant DB as PostgreSQL
    C->>B: servicio.contratado (tipoServicio=CATERING)
    B->>K: entrega (message_id)
    K->>DB: BEGIN; ¿inbox tiene message_id? (si sí: ack sin efecto)
    alt reglas I-C1..I-C3 se cumplen y el contrato no está anulado
        K->>DB: calendario + entregas (dirección pendiente) + outbox(calendario.creado)
    else duración/fechas inválidas, solapado o contrato anulado
        K->>DB: outbox(calendario.rechazado, motivo_codigo)
    end
    K->>DB: inbox(message_id); COMMIT
    K->>B: ack
    Note over K,B: el relay publica el outbox con publisher confirms
    B->>C: calendario.creado | calendario.rechazado
```

Si `contrato.anulado` llega antes que `servicio.contratado`, queda en `contratos_anulados` y la contratación se rechaza con `CONTRATO_ANULADO`. Si llega después, el calendario pasa a `DESCARTADO`.

### Modificación de un día por el paciente

```mermaid
sequenceDiagram
    participant P as Paciente
    participant G as Gateway
    participant R as Router /calendarios
    participant U as Caso de uso
    participant A as CalendarioEntrega
    participant Repo as Repositorio
    P->>G: PATCH /catering/calendarios/{id}/entregas/{fecha}/direccion
    G->>R: JWT con rol=paciente y paciente_id
    R->>R: proteger (rol) · _exigir_pertenencia (paciente_id)
    R->>U: comando con fecha_solicitud = Reloj.hoy_negocio()
    U->>Repo: obtener_por_id
    U->>A: cambiar_direccion_entrega (guardas en orden)
    A-->>U: DireccionEntregaCambiada
    U->>Repo: guardar (agregado + outbox, misma transacción)
    R->>Repo: obtener_por_id (relee para devolver como su GET)
    R-->>P: 200 calendario (camelCase)
```

El commit de la sesión ocurre **antes** de enviar la respuesta (`Depends(get_db_session, scope="function")`), así un fallo de la base no llega al cliente como 200.

### Corte D-1

```mermaid
sequenceDiagram
    participant T as TareaCorteEntregas (cada 60 s)
    participant U as ConfirmarEntregasDelDiaUseCase
    participant DB as PostgreSQL
    T->>U: ejecutar()
    U->>U: ahora = Reloj (La Paz); antes de CORTE_HORA → fecha = hoy (recuperación); desde CORTE_HORA → fecha = mañana
    U->>DB: ¿cortes_entregas ya tiene la fecha? (si sí: nada)
    U->>DB: calendarios ACTIVO con entregas PROGRAMADA esa fecha
    U->>DB: INSERT cortes_entregas(fecha) + outbox(entregas_del_dia.confirmadas) si hay entregas
    Note over T,DB: con varias réplicas, la PK de la fecha hace perder a la segunda (IntegrityError → no publica)
```

Quedan fuera del corte los días `SIN_ENTREGA`, las entregas `CANCELADA` y los calendarios `COMPLETADO`, `DESCARTADO` o `PAUSADO`. Un calendario `CANCELADO` entra con las entregas que siguen `PROGRAMADA`: son las de los 2 días que la cancelación no alcanzó (R-5). Las entregas se ordenan por `(paciente_id, entrega_id)`; `numero_dia` es `(fecha - fecha_inicio) + 1`.

### Día de reposición

`incidencia_entrega.registrada` con `motivo = PAQUETE_DANADO` → `agregar_dia_reposicion`: crea una entrega `PROGRAMADA` en `fecha_fin + 1` con la dirección de la última entrega y el plan vinculado, extiende `fecha_fin` un día y emite `dia_reposicion.agregado`. La fecha nueva viaja después en el corte D-1.

## 13. Catálogo de errores

Todo error responde `{ "codigo": "...", "mensaje": "..." }` (D2). Los códigos y mensajes genéricos son los del catálogo común D2.1 (`CLAUDE.md`), implementados en `presentation/api/errores_genericos.py`. El status de cada código de dominio sale de una sola tabla, `STATUS_POR_CODIGO` (`presentation/api/errores.py`); lo que no figure allí es 400.

### Códigos propios

| Código | HTTP | Excepción | Caso |
|---|---|---|---|
| `ANTICIPACION_INSUFICIENTE` | 400 | `AnticipacionInsuficienteError` | Menos de 2 días entre hoy y la entrega |
| `FECHA_FUERA_DE_RANGO` | 400 | `FechaFueraDeRangoError` | La fecha no está en el período del calendario |
| `DURACION_INVALIDA` | 400 | `DuracionInvalidaError` | La duración no es de 15 o 30 días |
| `FECHAS_INVALIDAS` | 400 | `FechasInvalidasError` | La fecha de fin es anterior a la de inicio |
| `FECHA_FUERA_DEL_RANGO_ADMITIDO` | 400 | `FechaFueraDelRangoAdmitidoError` | Fecha fuera de 2000-01-01…2099-12-31 |
| `FECHA_INICIO_ILEGIBLE` | 400 | `FechaInicioIlegibleError` | El contrato trae una fecha de inicio ilegible (solo viaja en `calendario.rechazado`) |
| `ID_INVALIDO` | 400 | `IdInvalidoError` | UUID nulo de paciente o plan; también un UUID mal formado en la ruta o la query (sin excepción de dominio: ver las reglas de mapeo) |
| `CALENDARIO_NO_ENCONTRADO` | 400 | `CalendarioNoEncontradoError` | Id bien formado de un calendario inexistente |
| `ENTREGA_NO_ENCONTRADA` | 400 | `EntregaNoEncontradaError` | No hay entrega en esa fecha |
| `DIRECCION_HABITUAL_NO_ENCONTRADA` | 400 | `DireccionHabitualNoEncontradaError` | No hay dirección habitual con ese nombre |
| `PACIENTE_SIN_CALENDARIO_ACTIVO` | 400 | `PacienteSinCalendarioActivoError` | El paciente no tiene calendario activo |
| `ENTREGA_NO_MODIFICABLE` | 409 | `EntregaNoModificableError` | La entrega no está `PROGRAMADA` |
| `CALENDARIO_INACTIVO` | 409 | `CalendarioInactivoError` | El calendario no está `ACTIVO` |
| `DIRECCION_HABITUAL_DUPLICADA` | 409 | `DireccionHabitualDuplicadaError` | Ya existe una habitual con ese nombre |
| `CALENDARIO_SOLAPADO` | 409 | `CalendarioSolapadoError` | El paciente ya tiene un calendario activo |
| `CONTRATO_ANULADO` | 409 | `ContratoAnuladoError` | El contrato se anuló antes de la contratación (en la práctica solo viaja en `calendario.rechazado`) |

### Genéricos que este servicio produce

`SOLICITUD_INVALIDA` (también un cuerpo en snake_case), `VALOR_INVALIDO`, `DATO_FUERA_DE_RANGO` (texto más largo que la columna, carácter NUL), `CONFLICTO_DE_DATOS` (`IntegrityError` de una restricción sin código de negocio; la violación de `uq_calendarios_paciente_activo` responde 409 `CALENDARIO_SOLAPADO` y la de `uq_direcciones_calendario_nombre`, 409 `DIRECCION_HABITUAL_DUPLICADA`, cada una con mensaje fijo), `SOLICITUD_DEMASIADO_GRANDE` (413), `TIPO_DE_CONTENIDO_NO_SOPORTADO` (415), `RECURSO_NO_ENCONTRADO` (404, solo path inexistente, también con barra final), `METODO_NO_PERMITIDO` (405), `NO_AUTENTICADO` (401: sin token, token inválido o vencido), `ACCESO_DENEGADO` (403: rol insuficiente, varios `rol`, paciente sin claim `paciente_id` o calendario ajeno), `SERVICIO_NO_DISPONIBLE` (503: base o conexión inalcanzable) y `ERROR_INTERNO` (500, mensaje fijo, solo un bug real: ninguna entrada del cliente produce un 500).

Del catálogo común no los produce este servicio: `CONFLICTO_DE_CONCURRENCIA` (sin concurrencia optimista, §19) y `DEMASIADAS_SOLICITUDES` (429, límite de solicitudes del gateway; está en `errores_genericos.py` y en `POR_STATUS` solo para que un 429 responda con el formato común).

`REGLA_DE_NEGOCIO` es el código por defecto de la clase base `CateringDomainError` (`domain/exceptions/catering_exceptions.py`). Todas las subclases lo reemplazan por el suyo, así que no llega al cliente; si llegara, no está en `STATUS_POR_CODIGO` y respondería 400.

Reglas de mapeo: un `ValueError` del dominio (p. ej. dirección vacía) → `VALOR_INVALIDO` sin el texto original; un UUID inválido en ruta o query → `ID_INVALIDO`; cualquier otro campo inválido → `SOLICITUD_INVALIDA` con el nombre del campo. No se usa 422.

## 14. Persistencia

PostgreSQL 15 (`db_catering`), SQLAlchemy async con asyncpg. Esquema versionado con Alembic (`migrations/versions/`); `bd-ms-catering.sql` queda solo como respaldo manual.

| Tabla | Clave | Contenido |
|---|---|---|
| `calendarios_entrega` | `id` | Calendario. CHECK de estado y `fecha_fin >= fecha_inicio`; índices por `paciente_id` y `estado`; único parcial `uq_calendarios_contrato_id` (`contrato_id IS NOT NULL`) y `uq_calendarios_paciente_activo` (`estado = 'ACTIVO'`) |
| `entregas` | `id` | Una por día. FK `calendario_id` con `ON DELETE CASCADE`; CHECK de estado; índices por calendario, fecha y `(calendario_id, fecha)`; `direccion_pendiente` boolean |
| `direcciones_habituales` | `id` | Único `(calendario_id, nombre)` |
| `dias_sin_entrega` | `id` | Único `(calendario_id, fecha)` |
| `planes_nutricionales_conocidos` | `paciente_id` | Réplica del plan vigente por paciente |
| `cortes_entregas` | `fecha_entrega` | Corte D-1 ya confirmado; la PK hace idempotente el corte |
| `contratos_anulados` | `contrato_id` | Anulaciones que llegaron antes que su contratación |
| `outbox` | `id` | Eventos por publicar: `tipo`, `routing_key`, `payload` JSONB, `ocurrido_en`, `publicado_en`, `intentos`, `ultimo_error`, `fallido_en`, `correlation_id` (varchar 64, nullable; H3); índice parcial `ix_outbox_pendientes` sobre `ocurrido_en` donde `publicado_en IS NULL AND fallido_en IS NULL` |
| `eventos_procesados` | `message_id` | Inbox (M5) |

**Agregado completo.** Las colecciones de `CalendarioEntregaORM` son `lazy="raise"`; toda lectura pasa por `_EAGER` (`selectinload`) y nunca se usa `session.get()` para el agregado. Las colecciones se leen con orden explícito (`fecha`, `(fecha_creacion, id)`).

**Auditoría (D8).** `fecha_creacion` y `fecha_modificacion` (`timestamptz`) las fija `infrastructure/persistence/auditoria.py` en un `before_flush`, con el reloj de La Paz; el handler nunca las toca. Una fila hija modificada, creada o borrada también mueve la `fecha_modificacion` del calendario. Guardar sin cambios no mueve ninguna fecha. En HTTP se devuelven en UTC-4 con `-04:00` (`presentation/api/schemas/mappers.py`). `created_at` y `updated_at` de `calendarios_entrega` son columnas heredadas y no se usan.

**Concurrencia.** No hay columna de versión ni `xmin`. La base garantiza un calendario activo por paciente y un calendario por contrato (índices únicos parciales). Una `IntegrityError` en un endpoint responde 409 con el código de la regla cuando la restricción la respalda (`uq_calendarios_paciente_activo` → `CALENDARIO_SOLAPADO`, `uq_direcciones_calendario_nombre` → `DIRECCION_HABITUAL_DUPLICADA`) y 409 `CONFLICTO_DE_DATOS` en cualquier otro caso.

**Migraciones** (cadena lineal):

| Revisión | Contenido |
|---|---|
| `126a03743ded_esquema_inicial_catering` | Esquema inicial: calendarios, entregas, direcciones habituales y días sin entrega |
| `7c1e2a9b4d10_mensajeria_outbox_inbox` | `outbox` y `eventos_procesados` (inbox) |
| `9b3f5c2e8a71_planes_nutricionales_conocidos` | `planes_nutricionales_conocidos` (plan vigente por paciente) |
| `c4d8e2f61a90_saga_corte_y_auditoria` | `calendarios_entrega.contrato_id` con `uq_calendarios_contrato_id`, estado `DESCARTADO` en el CHECK, `fecha_creacion`/`fecha_modificacion` (D8) y `cortes_entregas` |
| `d7a1f3b9c2e4_direccion_pendiente_y_contratos_anulados` | `entregas.direccion_pendiente`, `contratos_anulados` y `uq_calendarios_paciente_activo` |
| `e5b2c8d1f3a7_outbox_tope_de_intentos` | `outbox.fallido_en` (tope de intentos del relay); `ix_outbox_pendientes` excluye las filas apartadas |
| `f8c3a6e2d9b1_outbox_correlation_id` | `outbox.correlation_id` varchar(64) nullable (H3); las filas anteriores quedan en NULL |

## 15. Plan de pruebas

| Capa | Carpeta | Marcador | Cómo se corre | Necesita |
|---|---|---|---|---|
| Unitarias | `tests/unit/` (domain, application, infrastructure, presentation) | — | `uv run pytest tests/unit -q` | nada |
| Integración | `tests/integration/` | `integration` | `uv run pytest -m integration -v` | PostgreSQL migrado (se omiten si falta) |
| Contrato (Pact) | `tests/contract/` (`consumer/`, `provider/` y el guardián estático `test_convenciones_contrato.py`) | `contract` | `uv run pytest -m contract -v` | PostgreSQL para el provider |

- **Cobertura (K4)**: oficial ≥ 80 % medida sobre `tests/unit` (`fail_under = 80` en `pyproject.toml`). Prohibido `pragma: no cover` y bajar `fail_under`.
- **Convenciones**: AAA, nombres en español, `asyncio_mode = "auto"`, dobles con `AsyncMock(spec=Puerto)`, fechas fijas. En `tests/unit/` no se doblan `AsyncSession` ni resultados de SQLAlchemy ni se levanta un cliente HTTP.
- **Integración**: cero mocks, aislamiento por transacción reversible (`create_savepoint`), sin `TRUNCATE`/`DELETE`/`DROP`; `test_convenciones_del_entorno.py` es el guardián.
- **Contratos**: el único pact vigente es `pacts/app-paciente-ms-catering.json` (consumer `app-paciente`, provider `ms-catering`, con autenticación activada).
- Tests destacados: `tests/integration/test_saga_corte_y_auditoria.py` (saga, corte D-1, auditoría), `test_consumidor_inbox_dlq.py` (inbox y DLQ), `test_errores_y_seguridad.py` (401/403/413/415/400), `test_respuestas_api.py` (camelCase y 200 con cuerpo), `test_correlacion.py` (H3: cabecera en éxitos y errores, outbox desde petición, mensaje, job y sin contexto).
- E2E del sistema y colección Postman `NUR-TRICENTER-Defensa`: viven en el repositorio ms-api-gateway.

## 16. Trazabilidad

| Regla | Código | Test principal |
|---|---|---|
| I-C1 duración 15/30 (RN-01b) | `calendario_entrega.py` (`DURACIONES_PERMITIDAS`) | `tests/unit/domain/test_calendario_creacion_y_saga.py` |
| I-C2 rango de fechas | `calendario_entrega.py` (`_verificar_rango_del_dominio`) | `tests/unit/domain/test_calendario_creacion_y_saga.py` |
| I-C3 un calendario activo | `calendario_entrega.py`, `orm_models.py` (`uq_calendarios_paciente_activo`) | `tests/unit/domain/test_calendario_creacion_y_saga.py`, `tests/integration/test_saga_corte_y_auditoria.py` |
| I-C4 habitual principal única | `calendario_entrega.py` | `tests/unit/domain/test_calendario_entrega.py` |
| Anticipación de 2 días | `value_objects.py`, `calendario_entrega.py` | `tests/unit/domain/test_value_objects.py`, `test_calendario_entrega.py`, `test_catering_services.py` |
| S2 autenticación por defecto, S3 roles | `security.py`, `main.py`, `calendarios.py` | `tests/unit/presentation/test_security.py`, `tests/integration/test_errores_y_seguridad.py` |
| S4 pertenencia por `paciente_id` | `security.py` (`verificar_pertenencia`), `calendarios.py` | `tests/unit/presentation/test_security.py`, `tests/integration/test_errores_y_seguridad.py` |
| Corte D-1 | `corte.py`, `confirmar_entregas_del_dia.py`, `corte_entregas.py` | `tests/unit/application/test_confirmar_entregas_del_dia.py`, `tests/integration/test_saga_corte_y_auditoria.py` |
| Día de reposición (D5) | `calendario_entrega.py` (`agregar_dia_reposicion`), `manejadores.py` | `tests/unit/domain/test_eventos_calendario.py`, `tests/unit/infrastructure/test_manejadores.py` |
| D7 reloj La Paz | `application/reloj.py`, `infrastructure/reloj.py` | `tests/unit/infrastructure/test_reloj.py` |
| Saga de contratación | `manejadores.py`, `eventos_integracion.py` | `tests/unit/infrastructure/test_manejadores.py`, `test_eventos_integracion.py`, `tests/integration/test_saga_corte_y_auditoria.py` |
| D8 fechas de auditoría | `auditoria.py`, `mappers.py` | `tests/unit/presentation/test_mappers_auditoria.py`, `tests/integration/test_auditoria_api.py` |
| Errores y respuestas (A5, D2, D2.1) | `errores.py`, `errores_genericos.py`, `limites.py`, `schemas.py` | `tests/unit/presentation/test_exception_handlers.py`, `test_limites.py`, `tests/integration/test_respuestas_api.py` |
| M2–M3 DLX, DLQ y reintento | `consumidor.py` (`decidir`) | `tests/unit/infrastructure/test_consumidor.py`, `tests/integration/test_consumidor_inbox_dlq.py` |
| M4 outbox | `calendario_repository_impl.py`, `outbox_relay.py` | `tests/unit/infrastructure/test_outbox_relay.py`, `tests/integration/test_saga_corte_y_auditoria.py`, `tests/integration/test_outbox_relay.py` (tope de intentos, broker caído y fallo único, con un exchange falso) |
| H3 `X-Correlation-Id` | `infrastructure/correlacion.py`, `presentation/api/correlacion.py`, `main.py`, `calendario_repository_impl.py`, `outbox_relay.py`, `consumidor.py`, `corte_entregas.py` | `tests/unit/infrastructure/test_correlacion.py`, `tests/unit/presentation/test_correlacion_middleware.py`, `tests/unit/infrastructure/test_outbox_relay.py`, `tests/integration/test_correlacion.py`, `tests/integration/test_outbox_relay.py` |
| M5 inbox | `consumidor.py`, `EventoProcesadoORM` | `tests/integration/test_consumidor_inbox_dlq.py` |
| H1 Consul | `infrastructure/discovery/consul.py` | `tests/unit/infrastructure/test_registro_consul.py` |
| H2 `/health` | `routers/health.py` | `tests/integration/test_errores_y_seguridad.py`, `tests/unit/presentation/test_composicion_de_la_app.py` |
| K4 contrato por evento | `pacts/app-paciente-ms-catering.json` | `tests/contract/` |

## 17. Guía de ejecución

### Variables de entorno (`infrastructure/config/settings.py`)

| Variable | Por defecto | Uso |
|---|---|---|
| `DATABASE_URL` | — (obligatoria, S6: sin ella no arranca) | Base de datos: `postgresql+asyncpg://postgres:<CATERING_DB_PASSWORD>@localhost:5433/db_catering` |
| `APP_ENV`, `LOG_LEVEL` | `development`, `INFO` | Entorno y nivel de log |
| `MAX_TAMANO_SOLICITUD_BYTES` | `1048576` | Límite de cuerpo (413) |
| `SERVICIO_NOMBRE`, `SERVICIO_PUERTO` | `ms-catering`, `8000` | Registro en Consul |
| `SERVICIO_DIRECCION` | vacío | Dirección que se anuncia en Consul y que usa su health check. Vacío = la IP del hostname; si no resuelve, `127.0.0.1` con un warning (R-19) |
| `CONSUL_URL` | vacío | Vacío = no se registra |
| `CONSUL_REREGISTRO_SEGUNDOS` | `10` | Cada cuánto se comprueba el registro en Consul y se rehace si se perdió (R-1) |
| `RABBITMQ_URL` | vacío | Vacío = no arrancan ni el relay ni el consumidor ni el corte D-1 |
| `RABBITMQ_EXCHANGE`, `RABBITMQ_COLA` | `nurtricenter.events`, `ms-catering.eventos` | Topología |
| `OUTBOX_INTERVALO_SEGUNDOS` | `2.0` | Vuelta del relay |
| `CORTE_HORA`, `CORTE_INTERVALO_SEGUNDOS` | `18:00`, `60.0` | Hora de corte (La Paz) y frecuencia del job |
| `AUTH_HABILITADA` | `true` | S2; apagarla exige `false` explícito y solo en desarrollo |
| `JWT_SECRET`, `JWT_ALGORITHM`, `JWT_ISSUER`, `JWT_AUDIENCE` | — (obligatorio con `AUTH_HABILITADA=true`: sin él la configuración no carga, R-8), `HS256`, `nurtricenter-gateway`, `nurtricenter-api` | S6, comunes a todos los servicios |

### Local

```bash
uv sync
docker compose up -d catering_db        # BD en el puerto 5433 del host (CATERING_DB_PORT para moverlo)
uv run alembic upgrade head             # el esquema lo crea Alembic (en Docker, `catering_migrate`)
uv run fastapi dev main.py              # API en el host, docs en /docs (solo APP_ENV=development, R-10)
```

En el host, Consul y RabbitMQ quedan desactivados por defecto. El `docker-compose.yml` del servicio necesita la red externa `nurtricenter_net`, que crea el compose del repositorio ms-api-gateway (Consul, RabbitMQ y gateway); `docker compose up -d` levanta `catering_db`, `catering_migrate` (Alembic) y `catering_api` (imagen `betonavarro/ms-catering:0.2.1`, puerto 8020). El sistema completo se levanta con `docker-compose.sistema.yml` del repositorio de sistema `nurtricenter-doc-mod-6`. Los secretos (`JWT_SECRET`, `RABBITMQ_USER`, `RABBITMQ_PASSWORD`, `CATERING_DB_PASSWORD`) salen del `.env` sin versionar y no tienen valor por defecto: sin ellos el compose no arranca (S6, R-8; plantilla en `.env.example`, guía en el README). `catering_migrate` corre con `AUTH_HABILITADA=false`: no atiende HTTP y no recibe el secreto.

Si la cola `ms-catering.eventos` ya existía sin argumentos de dead letter, RabbitMQ rechaza la nueva declaración (`PRECONDITION_FAILED`): en desarrollo hay que borrarla una vez.

## 18. Decisiones de diseño

| Decisión | Motivo |
|---|---|
| Un solo agregado `CalendarioEntrega`, cargado y guardado completo | Es la frontera de consistencia; `lazy="raise"` hace fallar pronto cualquier carga olvidada |
| El constructor rehidrata sin validar; `crear` valida | Los tests construyen calendarios cortos con `construir_calendario`; las reglas de creación viven en un solo lugar |
| `fecha_solicitud` la fija el servidor (`Reloj`) | D7: el cliente no puede adelantar «hoy»; los tests inyectan un reloj fijo |
| Error de recurso inexistente → 400 con código propio | D2: el 404 queda solo para un path que no existe |
| Todo éxito es 200 con cuerpo (A5) | Una escritura devuelve el calendario como su GET; se relee después del comando para traer las fechas de auditoría |
| HTTP en camelCase y eventos en snake_case | M7: cada productor conserva su estilo; los consumidores toleran ambos |
| Commit antes de responder (`scope="function"`) | Un fallo de la base nunca llega al cliente como 200 |
| 413/415 en un middleware ASGI propio (`LimitesDeSolicitud`) | Corta con `Content-Length` sin leer el cuerpo y cuenta bytes si llega por partes |
| `X-Correlation-Id` en un `ContextVar` y middleware ASGI propio (H3) | Cada petición, mensaje y ejecución del job corre en su propia tarea; el repositorio y el filtro de logging lo leen sin pasarlo por Application |
| Corte D-1 con recuperación del día de hoy  | Si el servicio estuvo caído desde la hora de corte hasta medianoche, el corte de hoy se publica tarde |
| Un fallo del inbox distinto del choque de la PK es transitorio | Otra restricción (p. ej. un calendario activo por paciente) se reintenta una vez y luego va a la DLQ |
| Duración de contrato solo como entero JSON | `int()` aceptaría `"15"`, `15.7` y `True` |
| Anulación anticipada registrada en `contratos_anulados` | La contratación posterior se rechaza en vez de crear un calendario para un contrato inexistente |
| Calendario cerrado no se descarta con `contrato.anulado` | El mensaje es válido y no debe ir a la DLQ (M6) |
| Dirección «Por definir» como estado explícito | D6: no se inventa un dato; producción y logística deciden qué hacer con una pendiente |
| Sin HTTP síncrono entre servicios (A4) | No hay puerto hacia ms-pacientes; los datos de otros servicios llegan por eventos |
| `/docs`, `/redoc` y `/openapi.json` solo con `APP_ENV=development` (R-10, `presentation/api/documentacion.py`) | Son anónimos: en Docker (`APP_ENV=docker`) el puerto directo no expone el contrato sin token; `app.openapi()` sigue disponible para los tests |

## 19. Desviaciones conocidas

| Desviación | Detalle |
|---|---|
| `Entrega.registrar_entrega()` y el campo `etiqueta` | Existen en el dominio y el ORM tiene columnas `etiqueta_*`, pero ningún flujo los usa ni el repositorio rehidrata la etiqueta |
| Sin control de concurrencia optimista | No hay versión ni `xmin`; `CONFLICTO_DE_CONCURRENCIA` está en el catálogo común pero este servicio no lo produce |
| `PAUSADO` sin método de dominio | Solo llegaría por rehidratación |
| Columnas heredadas `created_at` y `updated_at` | Se conservan y no se usan; las vigentes son `fecha_creacion` y `fecha_modificacion` |
| Hallazgos pendientes del servicio | `tests/README.md` §8 lista los hallazgos documentados sin corregir |

## 20. Fuera de alcance

- Facturación y contratos (BC3), producción de alimentos (BC5) y rutas de entrega (BC6).
- Pacientes y evaluación (BC1): catering no consulta datos del paciente por HTTP (A4).
- Registro de la entrega realizada y de la evidencia: lo hace logística.
- Pausa de un calendario.
- Notificaciones al paciente y pagos.

## 21. Integración del Módulo 5

| Aspecto | Implementación |
|---|---|
| Exchange | `nurtricenter.events`, topic, durable (`infrastructure/messaging/outbox_relay.py`, `consumidor.py`) |
| Cola | `ms-catering.eventos`, durable, enlazada con una routing key por manejador de `REACCIONES` |
| DLX y DLQ (M2) | Exchange direct durable `nurtricenter.events.dlx` y cola `ms-catering.eventos.dlq` enlazada con la routing key `ms-catering.eventos`. La cola principal lleva `x-dead-letter-exchange` y `x-dead-letter-routing-key` |
| Reintento y DLQ (M3) | `decidir()`: contrato incumplido (`MensajeInvalidoError`: sin manejador, JSON inválido, payload no objeto, `KeyError`/`TypeError`/`ValueError` en el manejador) o regla de negocio (`CateringDomainError`) → **directo a la DLQ**; fallo transitorio → un reintento (`nack(requeue=True)` tras 1 s) y, si ya venía `redelivered`, a la DLQ. `prefetch_count=10`; `connect_robust` reconecta solo |
| Outbox (M4) | La fila de `outbox` se escribe en la **misma sesión y transacción** que el agregado (`guardar`, `registrar_rechazo`, `registrar_corte`). `OutboxRelay` lee lotes de 50 con `FOR UPDATE SKIP LOCKED` (varias réplicas), publica con publisher confirms (timeout 5 s), `message_id` = id de la fila de outbox, mensaje persistente. Si el broker no responde al abrir el exchange, corta la vuelta sin contar intentos. Si falla la publicación de una fila con el broker disponible, sube `intentos`, guarda `ultimo_error` y corta la vuelta para conservar el orden; al llegar a `TOPE_INTENTOS` (10) marca `fallido_en`, lo registra como error, reabre el exchange y sigue con la siguiente fila. **H3**: cada fila guarda `correlation_id` (el del contexto: petición, mensaje consumido o ejecución del job; sin contexto, uno nuevo) y el relay lo publica como propiedad AMQP `correlation_id`; una fila anterior sin valor sale con su id (= `message_id`) |
| Inbox (M5) | `eventos_procesados` (`message_id`, `routing_key`): efecto e inbox en **una sola transacción**. Sin `message_id` se usa el hash SHA-256 de la routing key y el cuerpo. Solo el choque con la restricción `eventos_procesados_pkey` es «ya procesado»; otra `IntegrityError` es transitoria |
| JWT (S2, S6) | HS256 con `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE` de las mismas variables que el resto; `sub`, `exp`, `iss`, `aud` obligatorios; autenticación activada por defecto |
| Consul (H1) | `RegistroConsul` se anuncia como `ms-catering` (ID `ms-catering-<hostname>`) con la IP del contenedor, tags `nurtricenter`, `python`, `fastapi` y un check HTTP a `/health` cada 5 s (timeout 3 s; R-12, deregistro tras 1 min crítico). Mantiene el registro sin bloquear el arranque: cada `CONSUL_REREGISTRO_SEGUNDOS` (10) hace `GET /v1/agent/service/{id}` y, si responde 404 (Consul reiniciado o todavía sin registro), lo vuelve a registrar (R-1). Solo si `CONSUL_URL` está definida |
| Salud (H2) | `/health` comprueba la base y, si hay `RABBITMQ_URL`, el broker (§11) |
| Reloj (D7) | Puerto `Reloj`, `ZONA_NEGOCIO = America/La_Paz`; el «hoy» de la anticipación y del corte D-1 sale de él |
| Correlación (H3) | Petición: middleware `CorrelacionDeSolicitud` (§11). Mensaje: el consumidor fija `correlation_id` (o el `message_id` efectivo, truncado a 64) mientras corren inbox, efecto y outbox. Job del corte D-1: un id nuevo por ejecución. Logs: `logging.basicConfig` con el formato `%(asctime)s %(levelname)s [%(correlation_id)s] %(name)s: %(message)s` y `FiltroDeCorrelacion` en los handlers del logger raíz (`-` sin contexto) |
| Procesos de fondo | `lifespan` (`presentation/api/main.py`) arranca, solo con `RABBITMQ_URL`, `OutboxRelay`, `ConsumidorEventos` y `TareaCorteEntregas`, y los detiene al cerrar, también si el arranque o el servicio salen por excepción (`try/finally`); si un cierre falla se loguea y los demás, incluida la baja en Consul, igual corren. Una cancelación no se captura: corta los cierres pendientes. `detener()` absorbe solo la cancelación de su tarea hija; si se cancela el propio `detener()`, la cancelación se propaga (`asyncio.current_task().cancelling()`) |
| Gateway (S1, S4) | Única entrada pública; emite el claim `paciente_id` del token que este servicio usa para la pertenencia |
