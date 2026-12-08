"""Add derived_from_id to templates for rule-edit revisions.

Revision ID: 0002_template_derived_from
Revises: 0001_initial_schema
Create Date: 2026-12-08 04:26:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_template_derived_from"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("templates", sa.Column("derived_from_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_templates_derived_from_id",
        "templates",
        "templates",
        ["derived_from_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_templates_derived_from_id", "templates", type_="foreignkey")
    op.drop_column("templates", "derived_from_id")
