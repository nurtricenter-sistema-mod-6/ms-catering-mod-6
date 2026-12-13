"""Contexto de correlación (H3): el `X-Correlation-Id` que acompaña una petición o un mensaje.

Lo fijan el middleware HTTP, el consumidor de eventos y el job del corte; lo leen el repositorio
(columna `outbox.correlation_id`) y el filtro de logging. Es un `ContextVar`: cada petición y
cada mensaje corren en su propia tarea y no se pisan.
"""
import logging
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

CABECERA = "X-Correlation-Id"

_PATRON = re.compile(r"[A-Za-z0-9._-]{1,64}")
_actual: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def es_valido(valor: str | None) -> bool:
    return valor is not None and _PATRON.fullmatch(valor) is not None


def nuevo() -> str:
    return uuid.uuid4().hex


def valido_o_nuevo(valor: str | None) -> str:
    return valor if es_valido(valor) else nuevo()


def actual() -> str | None:
    return _actual.get()


@contextmanager
def establecer(correlation_id: str) -> Iterator[str]:
    """Fija el id mientras dura el bloque y restaura el anterior al salir."""
    token = _actual.set(correlation_id)
    try:
        yield correlation_id
    finally:
        _actual.reset(token)


class FiltroDeCorrelacion(logging.Filter):
    """Agrega `correlation_id` a cada registro (`-` si no hay contexto). Va en el handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = actual() or "-"
        return True
