from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from catering.domain.model import (
    CalendarioEntrega,
    DiaSinEntrega,
    DireccionEntrega,
    DireccionHabitual,
    Entrega,
    EstadoCalendario,
    EstadoEntrega,
)
import catering.infrastructure.persistence.auditoria  # noqa: F401  (registra el before_flush de D8)
from catering.domain.model.corte import EntregasDelDiaConfirmadas
from catering.infrastructure import correlacion
from catering.domain.model.eventos import CalendarioRechazado
from catering.domain.repositories import CalendarioEntregaRepository
from catering.infrastructure.messaging.eventos_integracion import (
    MensajeIntegracion,
    a_mensaje,
    corte_a_mensaje,
    rechazo_a_mensaje,
)
from catering.infrastructure.persistence.orm_models import (
    CalendarioEntregaORM,
    ContratoAnuladoORM,
    CorteEntregasORM,
    OutboxORM,
    DiaSinEntregaORM,
    DireccionHabitualORM,
    EntregaORM,
    PlanNutricionalConocidoORM,
)


def _direccion_from_orm(row: EntregaORM | DireccionHabitualORM) -> DireccionEntrega:
    return DireccionEntrega(
        direccion=row.direccion,
        referencia=row.referencia,
        zona=row.zona,
        latitud=Decimal(str(row.latitud)) if row.latitud is not None else None,
        longitud=Decimal(str(row.longitud)) if row.longitud is not None else None,
        # Solo las entregas guardan el estado pendiente (D6): una habitual siempre es real.
        pendiente=bool(getattr(row, "direccion_pendiente", False)),
    )


def _entrega_from_orm(row: EntregaORM) -> Entrega:
    return Entrega(
        id=row.id,
        calendario_id=row.calendario_id,
        fecha=row.fecha,
        estado=EstadoEntrega(row.estado),
        direccion=_direccion_from_orm(row),
        plan_nutricional_id=row.plan_nutricional_id,
        fecha_creacion=row.fecha_creacion,
        fecha_modificacion=row.fecha_modificacion,
    )


def _dir_habitual_from_orm(row: DireccionHabitualORM) -> DireccionHabitual:
    return DireccionHabitual(
        id=row.id,
        calendario_id=row.calendario_id,
        paciente_id=row.paciente_id,
        nombre=row.nombre,
        direccion=_direccion_from_orm(row),
        es_principal=row.es_principal,
        fecha_creacion=row.fecha_creacion,
        fecha_modificacion=row.fecha_modificacion,
    )


def _calendario_from_orm(row: CalendarioEntregaORM) -> CalendarioEntrega:
    entregas = [_entrega_from_orm(e) for e in row.entregas]
    dirs_habituales = [_dir_habitual_from_orm(d) for d in row.direcciones_habituales]
    dias_sin = [DiaSinEntrega(fecha=d.fecha, motivo=d.motivo) for d in row.dias_sin_entrega]
    return CalendarioEntrega(
        id=row.id,
        paciente_id=row.paciente_id,
        fecha_inicio=row.fecha_inicio,
        fecha_fin=row.fecha_fin,
        estado=EstadoCalendario(row.estado),
        entregas=entregas,
        direcciones_habituales=dirs_habituales,
        dias_sin_entrega=dias_sin,
        plan_nutricional_id=row.plan_nutricional_id,
        contrato_id=row.contrato_id,
        fecha_creacion=row.fecha_creacion,
        fecha_modificacion=row.fecha_modificacion,
    )


def _entrega_to_orm(entrega: Entrega) -> EntregaORM:
    return EntregaORM(
        id=entrega.id,
        calendario_id=entrega.calendario_id,
        fecha=entrega.fecha,
        estado=entrega.estado.value,
        direccion=entrega.direccion.direccion,
        referencia=entrega.direccion.referencia,
        zona=entrega.direccion.zona,
        latitud=float(entrega.direccion.latitud) if entrega.direccion.latitud is not None else None,
        longitud=float(entrega.direccion.longitud) if entrega.direccion.longitud is not None else None,
        direccion_pendiente=entrega.direccion.pendiente,
        plan_nutricional_id=entrega.plan_nutricional_id,
        etiqueta_nombre_paciente=entrega.etiqueta.nombre_paciente if entrega.etiqueta else None,
        etiqueta_codigo_paciente=entrega.etiqueta.codigo_paciente if entrega.etiqueta else None,
        etiqueta_numero_id=entrega.etiqueta.numero_identificacion if entrega.etiqueta else None,
    )


def _dir_habitual_to_orm(d: DireccionHabitual) -> DireccionHabitualORM:
    return DireccionHabitualORM(
        id=d.id,
        calendario_id=d.calendario_id,
        paciente_id=d.paciente_id,
        nombre=d.nombre,
        direccion=d.direccion.direccion,
        referencia=d.direccion.referencia,
        zona=d.direccion.zona,
        latitud=float(d.direccion.latitud) if d.direccion.latitud is not None else None,
        longitud=float(d.direccion.longitud) if d.direccion.longitud is not None else None,
        es_principal=d.es_principal,
    )


# El agregado se lee siempre completo: es la frontera de consistencia del BC.
# `selectinload` (un SELECT ... IN por colección) en vez de `joinedload`: tres
# JOIN sobre colecciones multiplican filas (entregas × direcciones × días).
_EAGER = [
    selectinload(CalendarioEntregaORM.entregas),
    selectinload(CalendarioEntregaORM.direcciones_habituales),
    selectinload(CalendarioEntregaORM.dias_sin_entrega),
]


class CalendarioEntregaRepositoryImpl(CalendarioEntregaRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def guardar(self, calendario: CalendarioEntrega) -> None:
        await self._persistir(calendario)
        # Transactional Outbox: los eventos se insertan en la MISMA sesión que el agregado,
        # así se confirman (o se descartan) junto con él. El relay los publica después.
        for evento in calendario.extraer_eventos():
            self._al_outbox(a_mensaje(evento, calendario))

    def _al_outbox(self, mensaje: MensajeIntegracion) -> None:
        self._session.add(
            OutboxORM(
                tipo=mensaje.tipo,
                routing_key=mensaje.routing_key,
                payload=mensaje.payload,
                ocurrido_en=mensaje.ocurrido_en,
                correlation_id=correlacion.actual() or correlacion.nuevo(),  # H3
            )
        )

    async def registrar_rechazo(self, rechazo: CalendarioRechazado) -> None:
        # Sin agregado que guardar; la respuesta de la saga va al outbox de esta transacción.
        self._al_outbox(rechazo_a_mensaje(rechazo))

    async def corte_registrado(self, fecha_entrega: date) -> bool:
        return await self._session.get(CorteEntregasORM, fecha_entrega) is not None

    async def registrar_corte(self, corte: EntregasDelDiaConfirmadas) -> None:
        # La fila del corte y su mensaje van juntos; la PK de la fecha evita un segundo corte.
        self._session.add(
            CorteEntregasORM(
                fecha_entrega=corte.fecha_entrega,
                total_entregas=len(corte.entregas),
                confirmado_en=corte.confirmado_en,
            )
        )
        # Sin entregas no hay nada que producir: el corte queda registrado pero no se publica.
        if corte.entregas:
            self._al_outbox(corte_a_mensaje(corte))
        await self._session.flush()

    async def _persistir(self, calendario: CalendarioEntrega) -> None:
        # Se recarga la fila con sus colecciones. `session.get()` no basta: la
        # fila que leyó `obtener_por_id` ya se tradujo a dominio y el identity map
        # (de referencias débiles) puede haberla soltado; entonces `get()` vuelve
        # a la base sin colecciones y la sincronización de abajo intentaría una
        # carga perezosa, imposible en asyncio.
        result = await self._session.execute(
            select(CalendarioEntregaORM)
            .where(CalendarioEntregaORM.id == calendario.id)
            .options(*_EAGER)
        )
        existing = result.scalar_one_or_none()
        if existing is None:
            orm = CalendarioEntregaORM(
                id=calendario.id,
                paciente_id=calendario.paciente_id,
                fecha_inicio=calendario.fecha_inicio,
                fecha_fin=calendario.fecha_fin,
                estado=calendario.estado.value,
                plan_nutricional_id=calendario.plan_nutricional_id,
                contrato_id=calendario.contrato_id,
            )
            for entrega in calendario.entregas:
                orm.entregas.append(_entrega_to_orm(entrega))
            for d in calendario.direcciones_habituales:
                orm.direcciones_habituales.append(_dir_habitual_to_orm(d))
            for dia in calendario.dias_sin_entrega:
                orm.dias_sin_entrega.append(
                    DiaSinEntregaORM(
                        id=uuid4(),
                        calendario_id=calendario.id,
                        fecha=dia.fecha,
                        motivo=dia.motivo,
                    )
                )
            self._session.add(orm)
        else:
            existing.estado = calendario.estado.value
            existing.fecha_fin = calendario.fecha_fin
            existing.plan_nutricional_id = calendario.plan_nutricional_id

            # Sync entregas
            existing_entrega_ids = {e.id for e in existing.entregas}
            domain_entrega_ids = {e.id for e in calendario.entregas}

            for e_orm in list(existing.entregas):
                if e_orm.id not in domain_entrega_ids:
                    await self._session.delete(e_orm)

            for entrega in calendario.entregas:
                e_orm = next((e for e in existing.entregas if e.id == entrega.id), None)
                if e_orm is None:
                    existing.entregas.append(_entrega_to_orm(entrega))
                else:
                    e_orm.estado = entrega.estado.value
                    e_orm.plan_nutricional_id = entrega.plan_nutricional_id
                    e_orm.direccion = entrega.direccion.direccion
                    e_orm.referencia = entrega.direccion.referencia
                    e_orm.zona = entrega.direccion.zona
                    e_orm.latitud = float(entrega.direccion.latitud) if entrega.direccion.latitud is not None else None
                    e_orm.longitud = float(entrega.direccion.longitud) if entrega.direccion.longitud is not None else None
                    e_orm.direccion_pendiente = entrega.direccion.pendiente

            # Sync direcciones habituales
            domain_dir_ids = {d.id for d in calendario.direcciones_habituales}
            for d_orm in list(existing.direcciones_habituales):
                if d_orm.id not in domain_dir_ids:
                    await self._session.delete(d_orm)
            for d in calendario.direcciones_habituales:
                d_orm = next((x for x in existing.direcciones_habituales if x.id == d.id), None)
                if d_orm is None:
                    existing.direcciones_habituales.append(_dir_habitual_to_orm(d))
                else:
                    # I-C4: registrar otra principal desmarca la anterior.
                    d_orm.es_principal = d.es_principal

            # Sync dias sin entrega
            existing_fechas = {d.fecha for d in existing.dias_sin_entrega}
            for dia in calendario.dias_sin_entrega:
                if dia.fecha not in existing_fechas:
                    existing.dias_sin_entrega.append(
                        DiaSinEntregaORM(
                            id=uuid4(),
                            calendario_id=calendario.id,
                            fecha=dia.fecha,
                            motivo=dia.motivo,
                        )
                    )

    async def obtener_por_id(self, id: UUID) -> CalendarioEntrega | None:
        stmt = (
            select(CalendarioEntregaORM)
            .where(CalendarioEntregaORM.id == id)
            .options(*_EAGER)
        )
        result = await self._session.execute(stmt)
        row = result.unique().scalar_one_or_none()
        return _calendario_from_orm(row) if row else None

    async def obtener_por_contrato(self, contrato_id: UUID) -> CalendarioEntrega | None:
        stmt = (
            select(CalendarioEntregaORM)
            .where(CalendarioEntregaORM.contrato_id == contrato_id)
            .options(*_EAGER)
        )
        result = await self._session.execute(stmt)
        row = result.unique().scalar_one_or_none()
        return _calendario_from_orm(row) if row else None

    async def obtener_por_paciente(self, paciente_id: UUID) -> CalendarioEntrega | None:
        stmt = (
            select(CalendarioEntregaORM)
            .where(
                CalendarioEntregaORM.paciente_id == paciente_id,
                CalendarioEntregaORM.estado == EstadoCalendario.ACTIVO.value,
            )
            .options(*_EAGER)
        )
        result = await self._session.execute(stmt)
        row = result.unique().scalar_one_or_none()
        return _calendario_from_orm(row) if row else None

    async def listar_con_entregas_en_fecha(self, fecha: date) -> list[CalendarioEntrega]:
        stmt = (
            select(CalendarioEntregaORM)
            .join(CalendarioEntregaORM.entregas)
            .where(
                EntregaORM.fecha == fecha,
                EntregaORM.estado == EstadoEntrega.PROGRAMADA.value,
            )
            .options(*_EAGER)
        )
        result = await self._session.execute(stmt)
        rows = result.unique().scalars().all()
        return [_calendario_from_orm(r) for r in rows]

    async def listar_activos(self) -> list[CalendarioEntrega]:
        stmt = (
            select(CalendarioEntregaORM)
            .where(CalendarioEntregaORM.estado == EstadoCalendario.ACTIVO.value)
            .options(*_EAGER)
        )
        result = await self._session.execute(stmt)
        rows = result.unique().scalars().all()
        return [_calendario_from_orm(r) for r in rows]

    async def registrar_contrato_anulado(self, contrato_id: UUID, paciente_id: UUID) -> None:
        # Idempotente: una anulación repetida no hace nada (M6).
        await self._session.execute(
            pg_insert(ContratoAnuladoORM)
            .values(contrato_id=contrato_id, paciente_id=paciente_id)
            .on_conflict_do_nothing(index_elements=[ContratoAnuladoORM.contrato_id])
        )

    async def contrato_esta_anulado(self, contrato_id: UUID) -> bool:
        return await self._session.get(ContratoAnuladoORM, contrato_id) is not None

    async def recordar_plan_nutricional(self, paciente_id: UUID, plan_nutricional_id: UUID) -> None:
        await self._session.merge(
            PlanNutricionalConocidoORM(paciente_id=paciente_id, plan_nutricional_id=plan_nutricional_id)
        )

    async def plan_nutricional_vigente(self, paciente_id: UUID) -> UUID | None:
        fila = await self._session.get(PlanNutricionalConocidoORM, paciente_id)
        return fila.plan_nutricional_id if fila is not None else None

    async def olvidar_plan_nutricional(self, paciente_id: UUID) -> None:
        await self._session.execute(
            delete(PlanNutricionalConocidoORM).where(PlanNutricionalConocidoORM.paciente_id == paciente_id)
        )
