"""outbox: correlation_id (H3)

Revision ID: f8c3a6e2d9b1
Revises: e5b2c8d1f3a7
Create Date: 2026-12-12 18:00:00.000000

Aditiva: no borra columnas ni filas.
- outbox.correlation_id: id de correlación del contexto que escribió la fila (petición HTTP,
  mensaje consumido o job). El relay lo publica como propiedad AMQP `correlation_id`. Es nullable:
  las filas anteriores quedan en NULL y salen con su `message_id`.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f8c3a6e2d9b1'
down_revision: Union[str, Sequence[str], None] = 'e5b2c8d1f3a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('outbox', sa.Column('correlation_id', sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column('outbox', 'correlation_id')
