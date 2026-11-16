import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.create_table(
        "agent_run",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("request_id", sa.String, nullable=False, unique=True),
        sa.Column("payload_hash", sa.String, nullable=False),
        sa.Column("predecessor_run_id", sa.String, unique=True),
        sa.Column("data", sa.JSON, nullable=False),
    )
    op.create_table(
        "run_event",
        sa.Column("event_id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String),
        sa.Column("data", sa.JSON, nullable=False),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_run_event_run_id", "run_event", ["run_id"])
    op.create_table(
        "agent_checkpoint",
        sa.Column("run_id", sa.String, primary_key=True),
        sa.Column("sdk_version", sa.String, nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
    )
    op.create_table(
        "control_request",
        sa.Column("request_id", sa.String, primary_key=True),
        sa.Column("run_id", sa.String, nullable=False),
        sa.Column("payload_hash", sa.String, nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
    )
    op.create_index("ix_control_request_run_id", "control_request", ["run_id"])
    op.create_table(
        "tool_effect",
        sa.Column("operation_key", sa.String, primary_key=True),
        sa.Column("payload_hash", sa.String, nullable=False),
        sa.Column("job_id", sa.String),
        sa.Column("data", sa.JSON, nullable=False),
    )
    op.create_index("ix_tool_effect_job_id", "tool_effect", ["job_id"])


def downgrade() -> None:
    for name in ("tool_effect", "control_request", "agent_checkpoint", "run_event", "agent_run"):
        op.drop_table(name)
