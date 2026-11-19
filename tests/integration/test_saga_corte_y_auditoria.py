"""Integración de P4 contra PostgreSQL real: saga de catering (S22), corte D-1 (S11) y auditoría (S23).

Los mensajes entran por `ConsumidorEventos.procesar` con los manejadores reales, así se prueba
la misma transacción que usa el broker: inbox + agregado + outbox. El aislamiento es el de
`test_consumidor_inbox_dlq.py`: una transacción externa que se revierte al terminar.
"""
import json
from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.requests import Request

from catering.application.reloj import Reloj
from catering.domain.model import CalendarioEntrega, DireccionEntrega, EstadoCalendario
from catering.domain.model.corte import EntregasDelDiaConfirmadas
from catering.infrastructure.messaging.consumidor import ConsumidorEventos
from catering.infrastructure.messaging.manejadores import MANEJADORES
from catering.infrastructure.persistence import auditoria
from catering.infrastructure.persistence.calendario_repository_impl import (
    CalendarioEntregaRepositoryImpl,
)
from catering.infrastructure.tareas.corte_entregas import TareaCorteEntregas
from catering.presentation.api.errores import manejar_error_de_base
from catering.infrastructure.persistence.orm_models import (
    CalendarioEntregaORM,
    EntregaORM,
    OutboxORM,
)

pytestmark = pytest.mark.integration

LA_PAZ = timezone(timedelta(hours=-4))
CREADO_EN = datetime(2026, 3, 1, 9, 0, tzinfo=LA_PAZ)
MODIFICADO_EN = datetime(2026, 3, 2, 10, 30, tzinfo=LA_PAZ)


class RelojFijo(Reloj):
    def __init__(self, ahora: datetime) -> None:
        self.instante = ahora

    def ahora(self) -> datetime:
        return self.instante


@pytest_asyncio.fixture
async def fabrica_sesion(motor_test):
    conexion = await motor_test.connect()
    transaccion = await conexion.begin()
    try:
        yield async_sessionmaker(
            bind=conexion, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
    finally:
        await transaccion.rollback()
        await conexion.close()


@pytest.fixture
def reloj_auditoria():
    reloj = RelojFijo(CREADO_EN)
    anterior = auditoria.usar_reloj(reloj)
    yield reloj
    auditoria.usar_reloj(anterior)


def _consumidor(fabrica_sesion) -> ConsumidorEventos:
    return ConsumidorEventos(fabrica_sesion, "amqp://sin-broker", "nurtricenter.events", "c", MANEJADORES)


def _servicio_contratado(contrato_id, paciente_id, duracion=15) -> bytes:
    return json.dumps({
        "contratoId": str(contrato_id),
        "pacienteId": str(paciente_id),
        "tipoServicio": "CATERING",
        "duracionDias": duracion,
        "fechaInicio": "2099-01-01T00:00:00",
    }).encode()


def _contrato_anulado(contrato_id, paciente_id) -> bytes:
    return json.dumps({
        "contratoId": str(contrato_id),
        "pacienteId": str(paciente_id),
        "tipoServicio": "CATERING",
        "motivoCodigo": "TIMEOUT",
        "motivo": "Sin respuesta del calendario",
    }).encode()


async def _outbox_de(fabrica_sesion, routing_key: str, campo: str, valor: str) -> list[OutboxORM]:
    async with fabrica_sesion() as session:
        filas = (await session.execute(select(OutboxORM).where(OutboxORM.routing_key == routing_key))).scalars()
        return [f for f in filas if f.payload.get(campo) == valor]


# ---------------------------------------------------------------------------
# Saga de catering (S22)
# ---------------------------------------------------------------------------

async def test_servicio_contratado_persiste_el_calendario_y_publica_creado_con_contrato_id(
    fabrica_sesion, reloj_auditoria
):
    # Arrange
    contrato_id, paciente_id = uuid4(), uuid4()

    # Act
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, paciente_id), str(uuid4())
    )

    # Assert
    async with fabrica_sesion() as session:
        calendario = await CalendarioEntregaRepositoryImpl(session).obtener_por_contrato(contrato_id)
    assert calendario.paciente_id == paciente_id
    assert calendario.contrato_id == contrato_id
    [mensaje] = await _outbox_de(fabrica_sesion, "calendario.creado", "contrato_id", str(contrato_id))
    assert mensaje.payload["calendario_id"] == str(calendario.id)


async def test_servicio_contratado_con_duracion_invalida_publica_rechazado_sin_crear_calendario(
    fabrica_sesion, reloj_auditoria
):
    # Arrange
    contrato_id, paciente_id = uuid4(), uuid4()

    # Act
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, paciente_id, duracion=20), str(uuid4())
    )

    # Assert
    async with fabrica_sesion() as session:
        assert await CalendarioEntregaRepositoryImpl(session).obtener_por_contrato(contrato_id) is None
    [mensaje] = await _outbox_de(fabrica_sesion, "calendario.rechazado", "contrato_id", str(contrato_id))
    assert mensaje.tipo == "CalendarioRechazado"
    assert mensaje.payload["paciente_id"] == str(paciente_id)
    assert mensaje.payload["motivo_codigo"] == "DURACION_INVALIDA"
    assert mensaje.payload["motivo"]


async def test_contrato_anulado_persiste_el_calendario_como_descartado(fabrica_sesion, reloj_auditoria):
    # Arrange
    contrato_id, paciente_id = uuid4(), uuid4()
    consumidor = _consumidor(fabrica_sesion)
    await consumidor.procesar("servicio.contratado", _servicio_contratado(contrato_id, paciente_id), str(uuid4()))

    # Act
    await consumidor.procesar("contrato.anulado", _contrato_anulado(contrato_id, paciente_id), str(uuid4()))

    # Assert
    async with fabrica_sesion() as session:
        repo = CalendarioEntregaRepositoryImpl(session)
        calendario = await repo.obtener_por_contrato(contrato_id)
        assert await repo.obtener_por_paciente(paciente_id) is None
    assert calendario.estado is EstadoCalendario.DESCARTADO


async def test_contrato_anulado_antes_del_servicio_contratado_publica_rechazado(
    fabrica_sesion, reloj_auditoria
):
    # Arrange (decisión 2A, L28): la anulación llega antes que la contratación.
    contrato_id, paciente_id = uuid4(), uuid4()
    consumidor = _consumidor(fabrica_sesion)
    await consumidor.procesar("contrato.anulado", _contrato_anulado(contrato_id, paciente_id), str(uuid4()))
    await consumidor.procesar("contrato.anulado", _contrato_anulado(contrato_id, paciente_id), str(uuid4()))

    # Act
    await consumidor.procesar("servicio.contratado", _servicio_contratado(contrato_id, paciente_id), str(uuid4()))

    # Assert
    async with fabrica_sesion() as session:
        repo = CalendarioEntregaRepositoryImpl(session)
        assert await repo.obtener_por_contrato(contrato_id) is None
        assert await repo.contrato_esta_anulado(contrato_id) is True
    [mensaje] = await _outbox_de(fabrica_sesion, "calendario.rechazado", "contrato_id", str(contrato_id))
    assert mensaje.payload["motivo_codigo"] == "CONTRATO_ANULADO"
    assert mensaje.payload["paciente_id"] == str(paciente_id)


async def test_servicio_contratado_persiste_la_direccion_como_pendiente(fabrica_sesion, reloj_auditoria):
    # Arrange
    contrato_id = uuid4()

    # Act
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), str(uuid4())
    )

    # Assert (INC-3 opción A)
    async with fabrica_sesion() as session:
        calendario = await CalendarioEntregaRepositoryImpl(session).obtener_por_contrato(contrato_id)
    assert all(e.direccion.pendiente for e in calendario.entregas)


async def test_la_base_rechaza_dos_calendarios_activos_del_mismo_paciente(fabrica_sesion, reloj_auditoria):
    # Arrange (decisión 5A, L28): I-C3 también la garantiza el índice único parcial.
    paciente_id = uuid4()
    direccion = DireccionEntrega(direccion="Av. Banzer 123")
    primero, segundo = (
        CalendarioEntrega.crear(paciente_id, date(2099, 3, 1), date(2099, 3, 15), direccion)
        for _ in range(2)
    )
    async with fabrica_sesion() as session, session.begin():
        await CalendarioEntregaRepositoryImpl(session).guardar(primero)

    # Act / Assert
    with pytest.raises(IntegrityError):
        async with fabrica_sesion() as session, session.begin():
            await CalendarioEntregaRepositoryImpl(session).guardar(segundo)


async def test_la_violacion_real_del_indice_de_calendario_activo_responde_409_calendario_solapado(
    fabrica_sesion, reloj_auditoria
):
    # Arrange (INC-34): el error tal como lo entrega asyncpg, sin dobles, llega al manejador HTTP.
    paciente_id = uuid4()
    direccion = DireccionEntrega(direccion="Av. Banzer 123")
    primero, segundo = (
        CalendarioEntrega.crear(paciente_id, date(2099, 3, 1), date(2099, 3, 15), direccion)
        for _ in range(2)
    )
    async with fabrica_sesion() as session, session.begin():
        await CalendarioEntregaRepositoryImpl(session).guardar(primero)
    with pytest.raises(IntegrityError) as violacion:
        async with fabrica_sesion() as session, session.begin():
            await CalendarioEntregaRepositoryImpl(session).guardar(segundo)

    # Act
    respuesta = await manejar_error_de_base(
        Request({"type": "http", "method": "POST", "path": "/calendarios", "headers": []}),
        violacion.value,
    )

    # Assert
    assert respuesta.status_code == 409
    assert json.loads(respuesta.body) == {
        "codigo": "CALENDARIO_SOLAPADO",
        "mensaje": "El paciente ya tiene un calendario activo.",
    }


async def test_una_nueva_direccion_principal_persiste_desmarcando_la_anterior(
    fabrica_sesion, reloj_auditoria
):
    # Arrange (decisión 9A, L28)
    calendario = CalendarioEntrega.crear(
        uuid4(), date(2099, 4, 1), date(2099, 4, 15), DireccionEntrega(direccion="Av. Banzer 123")
    )
    calendario.registrar_direccion_habitual("casa", DireccionEntrega(direccion="Calle 1"), es_principal=True)
    async with fabrica_sesion() as session, session.begin():
        await CalendarioEntregaRepositoryImpl(session).guardar(calendario)

    # Act
    async with fabrica_sesion() as session, session.begin():
        repo = CalendarioEntregaRepositoryImpl(session)
        cargado = await repo.obtener_por_id(calendario.id)
        cargado.registrar_direccion_habitual("oficina", DireccionEntrega(direccion="Calle 2"), es_principal=True)
        await repo.guardar(cargado)

    # Assert
    async with fabrica_sesion() as session:
        releido = await CalendarioEntregaRepositoryImpl(session).obtener_por_id(calendario.id)
    assert [d.nombre for d in releido.direcciones_habituales if d.es_principal] == ["oficina"]


# ---------------------------------------------------------------------------
# Corte D-1 (S11)
# ---------------------------------------------------------------------------

async def test_registrar_corte_escribe_el_outbox_y_un_segundo_corte_de_la_fecha_falla(
    fabrica_sesion, reloj_auditoria
):
    # Arrange
    contrato_id, paciente_id = uuid4(), uuid4()
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, paciente_id), str(uuid4())
    )
    fecha = date(2099, 1, 3)
    async with fabrica_sesion() as session, session.begin():
        repo = CalendarioEntregaRepositoryImpl(session)
        corte = EntregasDelDiaConfirmadas.armar(fecha, await repo.listar_con_entregas_en_fecha(fecha), CREADO_EN)

    # Act
    async with fabrica_sesion() as session, session.begin():
        await CalendarioEntregaRepositoryImpl(session).registrar_corte(corte)

    # Assert
    async with fabrica_sesion() as session:
        assert await CalendarioEntregaRepositoryImpl(session).corte_registrado(fecha) is True
    [mensaje] = await _outbox_de(fabrica_sesion, "entregas_del_dia.confirmadas", "fecha_entrega", "2099-01-03")
    nuestras = [e for e in mensaje.payload["entregas"] if e["contrato_id"] == str(contrato_id)]
    assert len(nuestras) == 1
    assert nuestras[0]["numero_dia"] == 3
    assert nuestras[0]["direccion_entrega"]["direccion"] == "Por definir"
    # INC-3 opción A: la dirección que el paciente nunca definió viaja marcada como pendiente.
    assert nuestras[0]["direccion_pendiente"] is True
    with pytest.raises(IntegrityError):
        async with fabrica_sesion() as session, session.begin():
            await CalendarioEntregaRepositoryImpl(session).registrar_corte(corte)


async def test_corte_sin_entregas_se_registra_sin_publicar(fabrica_sesion, reloj_auditoria):
    # Arrange
    corte = EntregasDelDiaConfirmadas(fecha_entrega=date(2020, 1, 2), entregas=(), confirmado_en=CREADO_EN)

    # Act
    async with fabrica_sesion() as session, session.begin():
        await CalendarioEntregaRepositoryImpl(session).registrar_corte(corte)

    # Assert
    async with fabrica_sesion() as session:
        assert await CalendarioEntregaRepositoryImpl(session).corte_registrado(date(2020, 1, 2)) is True
    assert await _outbox_de(fabrica_sesion, "entregas_del_dia.confirmadas", "fecha_entrega", "2020-01-02") == []


# ---------------------------------------------------------------------------
# Auditoría (S23)
# ---------------------------------------------------------------------------

async def test_crear_fija_fecha_de_creacion_y_modificacion_en_calendario_y_entregas(
    fabrica_sesion, reloj_auditoria
):
    # Arrange
    contrato_id = uuid4()

    # Act
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), str(uuid4())
    )

    # Assert
    async with fabrica_sesion() as session:
        calendario = await CalendarioEntregaRepositoryImpl(session).obtener_por_contrato(contrato_id)
    assert calendario.fecha_creacion == CREADO_EN
    assert calendario.fecha_modificacion == CREADO_EN
    assert all(e.fecha_creacion == CREADO_EN for e in calendario.entregas)


async def test_cambiar_la_direccion_de_una_entrega_mueve_la_fecha_de_la_entrega_y_del_calendario(
    fabrica_sesion, reloj_auditoria
):
    # Arrange
    contrato_id = uuid4()
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), str(uuid4())
    )
    reloj_auditoria.instante = MODIFICADO_EN

    # Act — solo cambia el objeto de valor DireccionEntrega de una entrega hija.
    async with fabrica_sesion() as session, session.begin():
        repo = CalendarioEntregaRepositoryImpl(session)
        calendario = await repo.obtener_por_contrato(contrato_id)
        calendario.cambiar_direccion_entrega(
            date(2099, 1, 10), DireccionEntrega(direccion="Calle Libertad 456"), date(2099, 1, 1)
        )
        await repo.guardar(calendario)

    # Assert
    async with fabrica_sesion() as session:
        calendario = await CalendarioEntregaRepositoryImpl(session).obtener_por_contrato(contrato_id)
    cambiada = next(e for e in calendario.entregas if e.fecha == date(2099, 1, 10))
    intacta = next(e for e in calendario.entregas if e.fecha == date(2099, 1, 11))
    assert calendario.fecha_creacion == CREADO_EN
    assert calendario.fecha_modificacion == MODIFICADO_EN
    assert cambiada.fecha_modificacion == MODIFICADO_EN
    assert intacta.fecha_modificacion == CREADO_EN


async def test_guardar_sin_cambios_no_mueve_la_fecha_de_modificacion(fabrica_sesion, reloj_auditoria):
    # Arrange
    contrato_id = uuid4()
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), str(uuid4())
    )
    reloj_auditoria.instante = MODIFICADO_EN

    # Act
    async with fabrica_sesion() as session, session.begin():
        repo = CalendarioEntregaRepositoryImpl(session)
        await repo.guardar(await repo.obtener_por_contrato(contrato_id))

    # Assert
    async with fabrica_sesion() as session:
        filas = (
            await session.execute(
                select(CalendarioEntregaORM.fecha_modificacion).where(CalendarioEntregaORM.contrato_id == contrato_id)
            )
        ).scalars().all()
        entregas = (
            await session.execute(
                select(EntregaORM.fecha_modificacion)
                .join(CalendarioEntregaORM, EntregaORM.calendario_id == CalendarioEntregaORM.id)
                .where(CalendarioEntregaORM.contrato_id == contrato_id)
            )
        ).scalars().all()
    assert filas == [CREADO_EN]
    assert set(entregas) == {CREADO_EN}


# ---------------------------------------------------------------------------
# Job del corte D-1 (S11, S21)
# ---------------------------------------------------------------------------

async def test_el_job_del_corte_confirma_una_vez_por_fecha(fabrica_sesion, reloj_auditoria):
    # Arrange — víspera del 2099-01-05 después de la hora de corte de La Paz.
    contrato_id = uuid4()
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), str(uuid4())
    )
    tarea = TareaCorteEntregas(fabrica_sesion, RelojFijo(datetime(2099, 1, 4, 18, 30, tzinfo=LA_PAZ)), time(18, 0))

    # Act
    primero = await tarea.ejecutar_una_vez()
    segundo = await tarea.ejecutar_una_vez()

    # Assert
    assert (primero, segundo) == (True, False)
    [mensaje] = await _outbox_de(fabrica_sesion, "entregas_del_dia.confirmadas", "fecha_entrega", "2099-01-05")
    assert str(contrato_id) in {e["contrato_id"] for e in mensaje.payload["entregas"]}


async def test_el_job_del_corte_antes_de_la_hora_no_confirma_manana(fabrica_sesion, reloj_auditoria):
    # Arrange
    tarea = TareaCorteEntregas(fabrica_sesion, RelojFijo(datetime(2099, 1, 4, 17, 59, tzinfo=LA_PAZ)), time(18, 0))

    # Act
    await tarea.ejecutar_una_vez()

    # Assert
    async with fabrica_sesion() as session:
        assert await CalendarioEntregaRepositoryImpl(session).corte_registrado(date(2099, 1, 5)) is False


async def test_el_job_del_corte_recupera_el_corte_de_hoy_perdido(fabrica_sesion, reloj_auditoria):
    # Arrange — el servicio estuvo caído desde la hora de corte del 2099-01-03 hasta la medianoche.
    contrato_id = uuid4()
    await _consumidor(fabrica_sesion).procesar(
        "servicio.contratado", _servicio_contratado(contrato_id, uuid4()), str(uuid4())
    )
    tarea = TareaCorteEntregas(fabrica_sesion, RelojFijo(datetime(2099, 1, 4, 0, 5, tzinfo=LA_PAZ)), time(18, 0))

    # Act
    primero = await tarea.ejecutar_una_vez()
    segundo = await tarea.ejecutar_una_vez()

    # Assert
    assert (primero, segundo) == (True, False)
    [mensaje] = await _outbox_de(fabrica_sesion, "entregas_del_dia.confirmadas", "fecha_entrega", "2099-01-04")
    nuestras = [e for e in mensaje.payload["entregas"] if e["contrato_id"] == str(contrato_id)]
    assert [e["numero_dia"] for e in nuestras] == [4]
