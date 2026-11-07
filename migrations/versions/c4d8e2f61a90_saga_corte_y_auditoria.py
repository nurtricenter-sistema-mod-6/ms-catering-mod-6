"""saga de catering, corte D-1 y fechas de auditoria (P4: S11, S22, S23)

Revision ID: c4d8e2f61a90
Revises: 9b3f5c2e8a71
Create Date: 2026-11-06 12:00:00.000000

Aditiva: no borra columnas ni filas.
- calendarios_entrega.contrato_id (nullable) con índice único parcial: un calendario por contrato.
- Estado DESCARTADO admitido por el CHECK (S22: contrato.anulado).
- fecha_creacion / fecha_modificacion (timestamptz) en calendarios_entrega, entregas,
  direcciones_habituales y dias_sin_entrega; las filas existentes se completan desde
  created_at / updated_at del calendario. created_at y updated_at se conservan (legado).
- Tabla cortes_entregas: un corte D-1 por fecha de entrega.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c4d8e2f61a90'
down_revision: Union[str, Sequence[str], None] = '9b3f5c2e8a71'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_HIJAS = ("entregas", "direcciones_habituales", "dias_sin_entrega")


def _agregar_fechas(tabla: str) -> None:
    op.add_column(tabla, sa.Column('fecha_creacion', sa.DateTime(timezone=True), nullable=True))
    op.add_column(tabla, sa.Column('fecha_modificacion', sa.DateTime(timezone=True), nullable=True))


def _fechas_obligatorias(tabla: str) -> None:
    op.alter_column(tabla, 'fecha_creacion', nullable=False)
    op.alter_column(tabla, 'fecha_modificacion', nullable=False)


def upgrade() -> None:
    op.add_column('calendarios_entrega', sa.Column('contrato_id', sa.UUID(), nullable=True))
    op.create_index(
        'uq_calendarios_contrato_id',
        'calendarios_entrega',
        ['contrato_id'],
        unique=True,
        postgresql_where=sa.text('contrato_id IS NOT NULL'),
    )
    op.drop_constraint('ck_calendarios_estado', 'calendarios_entrega', type_='check')
    op.create_check_constraint(
        'ck_calendarios_estado',
        'calendarios_entrega',
        "estado IN ('ACTIVO', 'PAUSADO', 'COMPLETADO', 'CANCELADO', 'DESCARTADO')",
    )

    _agregar_fechas('calendarios_entrega')
    op.execute(
        "UPDATE calendarios_entrega SET fecha_creacion = created_at, fecha_modificacion = updated_at"
    )
    _fechas_obligatorias('calendarios_entrega')
    for tabla in _HIJAS:
        _agregar_fechas(tabla)
        op.execute(
            f"UPDATE {tabla} h SET fecha_creacion = c.created_at, fecha_modificacion = c.updated_at "
            "FROM calendarios_entrega c WHERE c.id = h.calendario_id"
        )
        _fechas_obligatorias(tabla)

    op.create_table('cortes_entregas',
    sa.Column('fecha_entrega', sa.Date(), nullable=False),
    sa.Column('total_entregas', sa.Integer(), nullable=False),
    sa.Column('confirmado_en', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('fecha_entrega')
    )


def downgrade() -> None:
    op.drop_table('cortes_entregas')
    for tabla in (*_HIJAS, 'calendarios_entrega'):
        op.drop_column(tabla, 'fecha_modificacion')
        op.drop_column(tabla, 'fecha_creacion')
    op.drop_constraint('ck_calendarios_estado', 'calendarios_entrega', type_='check')
    op.create_check_constraint(
        'ck_calendarios_estado',
        'calendarios_entrega',
        "estado IN ('ACTIVO', 'PAUSADO', 'COMPLETADO', 'CANCELADO')",
    )
    op.drop_index('uq_calendarios_contrato_id', table_name='calendarios_entrega')
    op.drop_column('calendarios_entrega', 'contrato_id')
