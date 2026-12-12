"""outbox: tope de intentos del relay

Revision ID: e5b2c8d1f3a7
Revises: d7a1f3b9c2e4
Create Date: 2026-12-12 16:00:00.000000

Aditiva: no borra columnas ni filas.
- outbox.fallido_en: el relay la fija cuando una fila falla TOPE_INTENTOS veces con el broker
  disponible; la fila se aparta y deja de bloquear a las que vienen detrás.
- ix_outbox_pendientes pasa a excluir también las filas apartadas.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e5b2c8d1f3a7'
down_revision: Union[str, Sequence[str], None] = 'd7a1f3b9c2e4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('outbox', sa.Column('fallido_en', sa.DateTime(timezone=True), nullable=True))
    op.drop_index('ix_outbox_pendientes', table_name='outbox')
    op.create_index(
        'ix_outbox_pendientes', 'outbox', ['ocurrido_en'],
        postgresql_where=sa.text('publicado_en IS NULL AND fallido_en IS NULL'),
    )


def downgrade() -> None:
    op.drop_index('ix_outbox_pendientes', table_name='outbox')
    op.create_index(
        'ix_outbox_pendientes', 'outbox', ['ocurrido_en'],
        postgresql_where=sa.text('publicado_en IS NULL'),
    )
    op.drop_column('outbox', 'fallido_en')
