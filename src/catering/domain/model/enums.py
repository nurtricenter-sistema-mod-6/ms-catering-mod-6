from enum import Enum


class EstadoCalendario(str, Enum):
    ACTIVO = "ACTIVO"
    PAUSADO = "PAUSADO"
    COMPLETADO = "COMPLETADO"
    CANCELADO = "CANCELADO"
    # S22: contrato.anulado (saga de catering) descarta el calendario; terminal y sin evento.
    DESCARTADO = "DESCARTADO"


class EstadoEntrega(str, Enum):
    PROGRAMADA = "PROGRAMADA"
    SIN_ENTREGA = "SIN_ENTREGA"
    CANCELADA = "CANCELADA"
    ENTREGADA = "ENTREGADA"
