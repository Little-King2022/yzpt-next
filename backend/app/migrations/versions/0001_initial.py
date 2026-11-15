# SPDX-License-Identifier: AGPL-3.0-only
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "entity",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("parent_id", sa.String),
        sa.Column("code", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
        sa.Column("created_at", sa.String, nullable=False),
        sa.Column("updated_at", sa.String, nullable=False),
        sa.Column("deleted_at", sa.String),
    )
    op.create_index("ix_entity_kind", "entity", ["kind"])
    op.create_index("ix_entity_parent_id", "entity", ["parent_id"])
    op.create_index(
        "uq_entity_code",
        "entity",
        ["kind", sa.text("COALESCE(parent_id, '')"), "code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL AND code != ''"),
    )
    op.create_table(
        "plot",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("observation_id", sa.String, sa.ForeignKey("entity.id"), nullable=False),
        sa.Column("field_id", sa.String, sa.ForeignKey("entity.id"), nullable=False),
        sa.Column("plot_code", sa.String, nullable=False),
        sa.Column("plot_seq", sa.Integer, nullable=False),
        sa.Column("geom", sa.JSON, nullable=False),
        sa.Column("crs", sa.String, nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
        sa.Column("created_at", sa.String, nullable=False),
        sa.Column("updated_at", sa.String, nullable=False),
        sa.UniqueConstraint("observation_id", "plot_code"),
    )
    op.create_index("ix_plot_observation_id", "plot", ["observation_id"])
    op.create_index("ix_plot_field_id", "plot", ["field_id"])


def downgrade() -> None:
    op.drop_table("plot")
    op.drop_table("entity")
