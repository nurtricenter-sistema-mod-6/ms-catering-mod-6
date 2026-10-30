from abc import ABC, abstractmethod
from datetime import date
from uuid import UUID

from catering.domain.model.calendario_entrega import CalendarioEntrega


class CalendarioEntregaRepository(ABC):

    @abstractmethod
    async def guardar(self, calendario: CalendarioEntrega) -> None: ...

    @abstractmethod
    async def obtener_por_id(self, id: UUID) -> CalendarioEntrega | None: ...

    @abstractmethod
    async def obtener_por_paciente(self, paciente_id: UUID) -> CalendarioEntrega | None: ...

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
