"""Fechas de auditoría (S23): `fecha_creacion` y `fecha_modificacion` las fija la persistencia.

Un `before_flush` de SQLAlchemy las pone con el reloj del negocio (America/La_Paz, -04:00),
nunca un handler. Las filas hijas (entregas, direcciones habituales, días sin entrega) son
parte del agregado CalendarioEntrega: si una cambia —también cuando lo único que cambia es un
objeto de valor embebido, como la `DireccionEntrega` de una entrega— se mueve además la fecha
de modificación del calendario dueño. Guardar sin cambios no mueve ninguna fecha.
"""
from sqlalchemy import event, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key

from catering.application.reloj import Reloj
from catering.infrastructure.persistence.orm_models import (
    CalendarioEntregaORM,
    DiaSinEntregaORM,
    DireccionHabitualORM,
    EntregaORM,
)
from catering.infrastructure.reloj import RelojSistema

_HIJAS = (EntregaORM, DireccionHabitualORM, DiaSinEntregaORM)
_AUDITABLES = (CalendarioEntregaORM, *_HIJAS)

_reloj: Reloj = RelojSistema()


def usar_reloj(reloj: Reloj) -> Reloj:
    """Cambia el reloj de la auditoría (los tests fijan uno) y devuelve el anterior."""
    global _reloj
    anterior, _reloj = _reloj, reloj
    return anterior


def _tocar_dueno(session: Session, calendario_id, ahora) -> None:
    dueno = session.identity_map.get(identity_key(CalendarioEntregaORM, calendario_id))
    if dueno is not None:
        dueno.fecha_modificacion = ahora
        return
    # El dueño no está cargado en la sesión: se actualiza en la base dentro del mismo flush.
    session.execute(
        update(CalendarioEntregaORM)
        .where(CalendarioEntregaORM.id == calendario_id)
        .values(fecha_modificacion=ahora)
    )


@event.listens_for(Session, "before_flush")
def _auditar(session: Session, _contexto, _instancias) -> None:
    ahora = _reloj.ahora()
    duenos_tocados = set()

    for fila in session.new:
        if isinstance(fila, _AUDITABLES):
            fila.fecha_creacion = fila.fecha_creacion or ahora
            fila.fecha_modificacion = ahora
            if isinstance(fila, _HIJAS):
                duenos_tocados.add(fila.calendario_id)

    for fila in session.dirty:
        if isinstance(fila, _AUDITABLES) and session.is_modified(fila, include_collections=False):
            fila.fecha_modificacion = ahora
            if isinstance(fila, _HIJAS):
                duenos_tocados.add(fila.calendario_id)

    for fila in session.deleted:
        if isinstance(fila, _HIJAS):
            duenos_tocados.add(fila.calendario_id)

    for calendario_id in duenos_tocados - {None}:
        _tocar_dueno(session, calendario_id, ahora)
