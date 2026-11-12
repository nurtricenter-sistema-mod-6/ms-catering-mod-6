"""direccion pendiente, contratos anulados y un calendario activo por paciente (P4 seguimiento, L28)

Revision ID: d7a1f3b9c2e4
Revises: c4d8e2f61a90
Create Date: 2026-11-07 10:00:00.000000

Aditiva: no borra columnas ni filas.
- entregas.direccion_pendiente (INC-3 opción A, D6): false por defecto; las filas que tienen la
  dirección provisional «Por definir» de un calendario por contrato se marcan como pendientes.
- Tabla contratos_anulados (decisión 2A): contrato.anulado que llegó antes de servicio.contratado.
- Índice único parcial uq_calendarios_paciente_activo (decisión 5A, I-C3). Si la base ya tuviera
  dos calendarios ACTIVO del mismo paciente, la creación falla y la migración no se aplica: se
  corrigen los datos a mano, nunca borrando desde aquí.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd7a1f3b9c2e4'
down_revision: Union[str, Sequence[str], None] = 'c4d8e2f61a90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'entregas',
        sa.Column('direccion_pendiente', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    )
    op.execute(
        "UPDATE entregas e SET direccion_pendiente = true "
        "FROM calendarios_entrega c "
        "WHERE c.id = e.calendario_id AND c.contrato_id IS NOT NULL AND e.direccion = 'Por definir'"
    )

    op.create_table('contratos_anulados',
    sa.Column('contrato_id', sa.UUID(), nullable=False),
    sa.Column('paciente_id', sa.UUID(), nullable=False),
    sa.Column('registrado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('contrato_id')
    )

    op.create_index(
        'uq_calendarios_paciente_activo',
        'calendarios_entrega',
        ['paciente_id'],
        unique=True,
        postgresql_where=sa.text("estado = 'ACTIVO'"),
    )


def downgrade() -> None:
    op.drop_index('uq_calendarios_paciente_activo', table_name='calendarios_entrega')
    op.drop_table('contratos_anulados')
    op.drop_column('entregas', 'direccion_pendiente')
