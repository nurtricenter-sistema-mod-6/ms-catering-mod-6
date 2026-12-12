from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from catering.domain.exceptions.catering_exceptions import (
    CalendarioInactivoError,
    CalendarioSolapadoError,
    DireccionHabitualDuplicadaError,
    DireccionHabitualNoEncontradaError,
    DuracionInvalidaError,
    EntregaNoEncontradaError,
    EntregaNoModificableError,
    FechaFueraDeRangoError,
    FechaFueraDelRangoAdmitidoError,
    FechasInvalidasError,
    IdInvalidoError,
    AnticipacionInsuficienteError,
)
from catering.domain.model.direccion_habitual import DireccionHabitual
from catering.domain.model.entrega import Entrega
from catering.domain.model.enums import EstadoCalendario, EstadoEntrega
from catering.domain.model.eventos import (
    CalendarioEntregaCancelado,
    CalendarioEntregaCompletado,
    CalendarioEntregaCreado,
    DiaReposicionAgregado,
    DiaSinEntregaMarcado,
    DireccionEntregaCambiada,
    EventoDominio,
)
from catering.domain.model.value_objects import AnticipacionMinima, DireccionEntrega, DiaSinEntrega

# I-C1 (RN-01b): un calendario de catering cubre el período contratado, de 15 o 30 días.
DURACIONES_PERMITIDAS = frozenset({15, 30})
# I-C2: rango de fechas que admite el dominio. Fuera de él la fecha es inválida
# y ninguna suma de días desborda `date` (el año 9999 daría un 500).
FECHA_MINIMA = date(2000, 1, 1)
FECHA_MAXIMA = date(2099, 12, 31)


class CalendarioEntrega:
    def __init__(
        self,
        id: UUID,
        paciente_id: UUID,
        fecha_inicio: date,
        fecha_fin: date,
        estado: EstadoCalendario,
        entregas: list[Entrega],
        direcciones_habituales: list[DireccionHabitual],
        dias_sin_entrega: list[DiaSinEntrega],
        plan_nutricional_id: UUID | None = None,
        contrato_id: UUID | None = None,
        fecha_creacion: datetime | None = None,
        fecha_modificacion: datetime | None = None,
    ):
        # Rehidratación: el constructor no valida (las reglas de creación viven en `crear`).
        self._id = id
        self._paciente_id = paciente_id
        self._fecha_inicio = fecha_inicio
        self._fecha_fin = fecha_fin
        self._estado = estado
        self._entregas: list[Entrega] = entregas
        self._direcciones_habituales: list[DireccionHabitual] = direcciones_habituales
        self._dias_sin_entrega: list[DiaSinEntrega] = dias_sin_entrega
        self._plan_nutricional_id = plan_nutricional_id
        self._contrato_id = contrato_id
        # D8: las fija la capa de persistencia; el dominio solo las expone.
        self._fecha_creacion = fecha_creacion
        self._fecha_modificacion = fecha_modificacion
        self._eventos: list[EventoDominio] = []

    # ------------------------------------------------------------------
    # Factory
    # ------------------------------------------------------------------

    @classmethod
    def crear(
        cls,
        paciente_id: UUID,
        fecha_inicio: date,
        fecha_fin: date,
        direccion_default: DireccionEntrega,
        plan_nutricional_id: UUID | None = None,
        contrato_id: UUID | None = None,
        calendario_activo_del_paciente: "CalendarioEntrega | None" = None,
    ) -> "CalendarioEntrega":
        # D6: un UUID nulo no identifica a nadie (id vacío ⇒ ID_INVALIDO).
        cls._verificar_id(paciente_id, "paciente_id")
        if plan_nutricional_id is not None:
            cls._verificar_id(plan_nutricional_id, "plan_nutricional_id")
        # I-C2: el rango y el orden de las fechas se validan antes que la duración.
        cls._verificar_rango_del_dominio(fecha_inicio, fecha_fin)
        if fecha_fin < fecha_inicio:
            raise FechasInvalidasError(fecha_inicio, fecha_fin)
        # I-C1 (RN-01b): 15 o 30 días, extremos incluidos.
        dias = (fecha_fin - fecha_inicio).days + 1
        if dias not in DURACIONES_PERMITIDAS:
            raise DuracionInvalidaError(dias)
        # I-C3: un solo calendario activo por paciente; otro sería un calendario solapado.
        if (
            calendario_activo_del_paciente is not None
            and calendario_activo_del_paciente.estado == EstadoCalendario.ACTIVO
        ):
            raise CalendarioSolapadoError(paciente_id, calendario_activo_del_paciente.id)

        calendario_id = uuid4()
        entregas: list[Entrega] = []
        current = fecha_inicio
        while current <= fecha_fin:
            entregas.append(
                Entrega.crear(
                    calendario_id=calendario_id,
                    fecha=current,
                    direccion=direccion_default,
                    plan_nutricional_id=plan_nutricional_id,
                )
            )
            current += timedelta(days=1)

        instance = cls(
            id=calendario_id,
            paciente_id=paciente_id,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
            estado=EstadoCalendario.ACTIVO,
            entregas=entregas,
            direcciones_habituales=[],
            dias_sin_entrega=[],
            plan_nutricional_id=plan_nutricional_id,
            contrato_id=contrato_id,
        )
        instance._eventos.append(
            CalendarioEntregaCreado(calendario_id=calendario_id, direccion_entrega=direccion_default)
        )
        return instance

    @classmethod
    def crear_para_contrato(
        cls,
        contrato_id: UUID,
        paciente_id: UUID,
        fecha_inicio: date,
        duracion_dias: int,
        direccion_default: DireccionEntrega,
        plan_nutricional_id: UUID | None = None,
        calendario_activo_del_paciente: "CalendarioEntrega | None" = None,
    ) -> "CalendarioEntrega":
        """Calendario de un contrato de catering (servicio.contratado, saga de contratación).

        El contrato trae la duración, no la fecha de fin: se valida la duración primero (I-C1),
        así un valor nulo o negativo responde DURACION_INVALIDA y no FECHAS_INVALIDAS.
        """
        if duracion_dias not in DURACIONES_PERMITIDAS:
            raise DuracionInvalidaError(duracion_dias)
        # I-C2: antes de sumar días, para que el año 9999 no desborde `date`.
        cls._verificar_rango_del_dominio(fecha_inicio, fecha_inicio)
        return cls.crear(
            paciente_id=paciente_id,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_inicio + timedelta(days=duracion_dias - 1),
            direccion_default=direccion_default,
            plan_nutricional_id=plan_nutricional_id,
            contrato_id=contrato_id,
            calendario_activo_del_paciente=calendario_activo_del_paciente,
        )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def id(self) -> UUID:
        return self._id

    @property
    def paciente_id(self) -> UUID:
        return self._paciente_id

    @property
    def fecha_inicio(self) -> date:
        return self._fecha_inicio

    @property
    def fecha_fin(self) -> date:
        return self._fecha_fin

    @property
    def estado(self) -> EstadoCalendario:
        return self._estado

    @property
    def plan_nutricional_id(self) -> UUID | None:
        return self._plan_nutricional_id

    @property
    def contrato_id(self) -> UUID | None:
        return self._contrato_id

    @property
    def fecha_creacion(self) -> datetime | None:
        return self._fecha_creacion

    @property
    def fecha_modificacion(self) -> datetime | None:
        return self._fecha_modificacion

    @property
    def entregas(self) -> list[Entrega]:
        return list(self._entregas)

    @property
    def direcciones_habituales(self) -> list[DireccionHabitual]:
        return list(self._direcciones_habituales)

    @property
    def dias_sin_entrega(self) -> list[DiaSinEntrega]:
        return list(self._dias_sin_entrega)

    @property
    def total_dias(self) -> int:
        return len(self._entregas)

    @property
    def eventos(self) -> list[EventoDominio]:
        return list(self._eventos)

    def extraer_eventos(self) -> list[EventoDominio]:
        """Devuelve los eventos pendientes y los vacía: el repositorio los pasa al outbox al guardar."""
        eventos, self._eventos = self._eventos, []
        return eventos

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def cambiar_direccion_entrega(
        self,
        fecha: date,
        nueva_direccion: DireccionEntrega,
        fecha_solicitud: date,
    ) -> None:
        self._verificar_activo()
        self._verificar_rango(fecha)
        self._verificar_anticipacion(fecha, fecha_solicitud)
        entrega = self._obtener_entrega(fecha)
        if not entrega.es_modificable:
            raise EntregaNoModificableError(fecha, entrega.estado.value)
        self._registrar_cambio_direccion(entrega, nueva_direccion, "MANUAL", None)

    def marcar_dia_sin_entrega(
        self,
        fecha: date,
        fecha_solicitud: date,
        motivo: str | None = None,
    ) -> None:
        self._verificar_activo()
        self._verificar_rango(fecha)
        self._verificar_anticipacion(fecha, fecha_solicitud)
        entrega = self._obtener_entrega(fecha)
        if not entrega.es_modificable:
            raise EntregaNoModificableError(fecha, entrega.estado.value)
        entrega.marcar_sin_entrega()
        dia = DiaSinEntrega(fecha=fecha, motivo=motivo)
        self._dias_sin_entrega.append(dia)
        self._eventos.append(
            DiaSinEntregaMarcado(
                calendario_id=self._id, entrega_id=entrega.id, fecha_entrega=fecha, motivo=motivo
            )
        )

    def asignar_direccion_habitual_a_dia(
        self,
        fecha: date,
        nombre_direccion: str,
        fecha_solicitud: date,
    ) -> None:
        self._verificar_activo()
        self._verificar_rango(fecha)
        self._verificar_anticipacion(fecha, fecha_solicitud)
        entrega = self._obtener_entrega(fecha)
        if not entrega.es_modificable:
            raise EntregaNoModificableError(fecha, entrega.estado.value)
        dir_habitual = self._obtener_direccion_habitual(nombre_direccion)
        self._registrar_cambio_direccion(
            entrega, dir_habitual.direccion, "DIRECCION_HABITUAL", nombre_direccion
        )

    def registrar_direccion_habitual(
        self,
        nombre: str,
        direccion: DireccionEntrega,
        es_principal: bool = False,
    ) -> None:
        if any(d.nombre == nombre for d in self._direcciones_habituales):
            raise DireccionHabitualDuplicadaError(nombre)
        # I-C4: a lo sumo una dirección habitual principal por calendario.
        if es_principal:
            for anterior in self._direcciones_habituales:
                anterior.desmarcar_principal()
        nueva = DireccionHabitual.crear(
            calendario_id=self._id,
            paciente_id=self._paciente_id,
            nombre=nombre,
            direccion=direccion,
            es_principal=es_principal,
        )
        self._direcciones_habituales.append(nueva)

    def vincular_plan_nutricional(self, plan_nutricional_id: UUID) -> None:
        """Asocia el plan (evento PlanNutricionalCreado) al calendario y a sus entregas pendientes."""
        self._verificar_activo()
        self._plan_nutricional_id = plan_nutricional_id
        for entrega in self._entregas:
            if entrega.estado == EstadoEntrega.PROGRAMADA:
                entrega.plan_nutricional_id = plan_nutricional_id

    def desvincular_plan_nutricional(self, plan_nutricional_id: UUID) -> None:
        """Quita el plan (PlanNutricionalFinalizado/Cancelado) del calendario y de sus entregas pendientes.

        El calendario sigue en su estado: su ciclo de vida lo rige el contrato, no el plan.
        Si el plan indicado no es el vinculado (evento tardío de un plan anterior), no hace nada.
        """
        if self._plan_nutricional_id != plan_nutricional_id:
            return
        self._plan_nutricional_id = None
        for entrega in self._entregas:
            if entrega.estado == EstadoEntrega.PROGRAMADA:
                entrega.plan_nutricional_id = None

    def agregar_dia_reposicion(self, motivo: str | None = None) -> Entrega:
        """Repone una entrega fallida por causa de la empresa: agrega un día al final del período.

        La nueva entrega nace PROGRAMADA en la dirección de la última entrega del calendario
        y con el plan vinculado; el período se extiende un día (fecha_fin + 1).
        """
        self._verificar_activo()
        ultima = max(self._entregas, key=lambda e: e.fecha)
        self._fecha_fin = self._fecha_fin + timedelta(days=1)
        reposicion = Entrega.crear(
            calendario_id=self._id,
            fecha=self._fecha_fin,
            direccion=ultima.direccion,
            plan_nutricional_id=self._plan_nutricional_id,
        )
        self._entregas.append(reposicion)
        # D5: la reposición es un hecho del negocio y se publica.
        self._eventos.append(
            DiaReposicionAgregado(
                calendario_id=self._id,
                entrega_id=reposicion.id,
                fecha_entrega=reposicion.fecha,
                motivo=motivo,
            )
        )
        return reposicion

    def completar_calendario(self) -> None:
        self._verificar_activo()
        self._estado = EstadoCalendario.COMPLETADO
        self._eventos.append(
            CalendarioEntregaCompletado(
                calendario_id=self._id,
                fecha_fin=self._fecha_fin,
                entregas_realizadas=sum(
                    1 for e in self._entregas if e.estado == EstadoEntrega.ENTREGADA
                ),
                dias_sin_entrega=sum(
                    1 for e in self._entregas if e.estado == EstadoEntrega.SIN_ENTREGA
                ),
            )
        )

    def cancelar_calendario(self, fecha_solicitud: date) -> None:
        """Cancela las entregas programadas desde `fecha_solicitud` + 2 días.

        La regla de 2 días de anticipación también rige la cancelación: hoy y mañana ya pueden
        estar confirmadas en el corte D-1, así que siguen PROGRAMADA y se entregan.
        """
        self._verificar_activo()
        self._estado = EstadoCalendario.CANCELADO
        anticipacion = AnticipacionMinima()
        canceladas: list[date] = []
        for entrega in self._entregas:
            if entrega.estado == EstadoEntrega.PROGRAMADA and anticipacion.es_valida(
                entrega.fecha, fecha_solicitud
            ):
                entrega.cancelar()
                canceladas.append(entrega.fecha)
        self._eventos.append(
            CalendarioEntregaCancelado(
                calendario_id=self._id, fechas_canceladas=tuple(sorted(canceladas))
            )
        )

    def descartar(self) -> None:
        """El contrato se anuló (saga de contratación) y el calendario no llega a usarse.

        Idempotente: descartar un calendario ya descartado no hace nada. No emite evento:
        `contrato.anulado` ya avisa a los demás servicios. Nunca se borra.
        """
        if self._estado == EstadoCalendario.DESCARTADO:
            return
        self._verificar_activo()
        self._estado = EstadoCalendario.DESCARTADO
        for entrega in self._entregas:
            if entrega.estado == EstadoEntrega.PROGRAMADA:
                entrega.cancelar()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _registrar_cambio_direccion(
        self,
        entrega: Entrega,
        nueva_direccion: DireccionEntrega,
        origen: str,
        nombre_direccion_habitual: str | None,
    ) -> None:
        anterior = entrega.direccion
        entrega.cambiar_direccion(nueva_direccion)
        self._eventos.append(
            DireccionEntregaCambiada(
                calendario_id=self._id,
                entrega_id=entrega.id,
                fecha_entrega=entrega.fecha,
                origen=origen,
                nombre_direccion_habitual=nombre_direccion_habitual,
                direccion_anterior=anterior,
                direccion_nueva=nueva_direccion,
            )
        )

    @staticmethod
    def _verificar_id(valor: UUID, campo: str) -> None:
        if valor.int == 0:
            raise IdInvalidoError(campo)

    @staticmethod
    def _verificar_rango_del_dominio(fecha_inicio: date, fecha_fin: date) -> None:
        for fecha in (fecha_inicio, fecha_fin):
            if not (FECHA_MINIMA <= fecha <= FECHA_MAXIMA):
                raise FechaFueraDelRangoAdmitidoError(fecha, FECHA_MINIMA, FECHA_MAXIMA)

    def _verificar_activo(self) -> None:
        if self._estado != EstadoCalendario.ACTIVO:
            raise CalendarioInactivoError(self._estado.value)

    def _verificar_rango(self, fecha: date) -> None:
        if not (self._fecha_inicio <= fecha <= self._fecha_fin):
            raise FechaFueraDeRangoError(fecha, self._fecha_inicio, self._fecha_fin)

    def _verificar_anticipacion(self, fecha_entrega: date, fecha_solicitud: date) -> None:
        anticipacion = AnticipacionMinima()
        if not anticipacion.es_valida(fecha_entrega, fecha_solicitud):
            raise AnticipacionInsuficienteError(
                fecha_entrega, fecha_solicitud, anticipacion.DIAS_REQUERIDOS
            )

    def _obtener_entrega(self, fecha: date) -> Entrega:
        for e in self._entregas:
            if e.fecha == fecha:
                return e
        raise EntregaNoEncontradaError(fecha)

    def _obtener_direccion_habitual(self, nombre: str) -> DireccionHabitual:
        for d in self._direcciones_habituales:
            if d.nombre == nombre:
                return d
        raise DireccionHabitualNoEncontradaError(nombre)
