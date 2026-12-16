"""planes nutricionales conocidos (plan vigente por paciente)

Revision ID: 9b3f5c2e8a71
Revises: 7c1e2a9b4d10
Create Date: 2026-10-29 01:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9b3f5c2e8a71"
down_revision: Union[str, Sequence[str], None] = "7c1e2a9b4d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Plan vigente de cada paciente: llega por plan_nutricional.creado antes que el calendario."""
	op.create_table(
		"planes_nutricionales_conocidos",
		sa.Column("paciente_id", sa.UUID(), nullable=False),
		sa.Column("plan_nutricional_id", sa.UUID(), nullable=False),
		sa.Column(
			"recibido_en",
			sa.DateTime(timezone=True),
			server_default=sa.text("now()"),
			nullable=False,
		),
		sa.PrimaryKeyConstraint("paciente_id"),
	)


def downgrade() -> None:
	op.drop_table("planes_nutricionales_conocidos")
