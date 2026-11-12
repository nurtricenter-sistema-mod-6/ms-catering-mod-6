from abc import ABC, abstractmethod
from datetime import date
from uuid import UUID

from catering.domain.model.calendario_entrega import CalendarioEntrega
from catering.domain.model.corte import EntregasDelDiaConfirmadas
from catering.domain.model.eventos import CalendarioRechazado


class CalendarioEntregaRepository(ABC):

    @abstractmethod
    async def guardar(self, calendario: CalendarioEntrega) -> None: ...

    @abstractmethod
    async def obtener_por_id(self, id: UUID) -> CalendarioEntrega | None: ...

    @abstractmethod
    async def obtener_por_paciente(self, paciente_id: UUID) -> CalendarioEntrega | None: ...

    # S22: el calendario de un contrato (idempotencia de servicio.contratado y contrato.anulado).
    @abstractmethod
    async def obtener_por_contrato(self, contrato_id: UUID) -> CalendarioEntrega | None: ...

    # S22: respuesta negativa de la saga; va al outbox en la transacción del mensaje recibido.
    @abstractmethod
    async def registrar_rechazo(self, rechazo: CalendarioRechazado) -> None: ...

    # S22 (decisión 2A, L28): una anulación que llega antes que su contratación queda registrada,
    # y la contratación posterior se rechaza con CONTRATO_ANULADO.
    @abstractmethod
    async def registrar_contrato_anulado(self, contrato_id: UUID, paciente_id: UUID) -> None: ...

    @abstractmethod
    async def contrato_esta_anulado(self, contrato_id: UUID) -> bool: ...

    # S11: el corte D-1 se registra una sola vez por fecha (idempotencia por fecha_entrega).
    @abstractmethod
    async def corte_registrado(self, fecha_entrega: date) -> bool: ...

    @abstractmethod
    async def registrar_corte(self, corte: EntregasDelDiaConfirmadas) -> None: ...

    @abstractmethod
    async def listar_con_entregas_en_fecha(self, fecha: date) -> list[CalendarioEntrega]: ...

    @abstractmethod
    async def listar_activos(self) -> list[CalendarioEntrega]: ...

    # Plan nutricional vigente del paciente (evento plan_nutricional.creado). Contratos exige
    # el plan ANTES de contratar catering (C2), así que el plan llega antes que el calendario:
    # se recuerda para vincularlo cuando servicio.contratado cree el calendario.
    @abstractmethod
    async def recordar_plan_nutricional(self, paciente_id: UUID, plan_nutricional_id: UUID) -> None: ...

    @abstractmethod
    async def plan_nutricional_vigente(self, paciente_id: UUID) -> UUID | None: ...

    @abstractmethod
    async def olvidar_plan_nutricional(self, paciente_id: UUID) -> None: ...
