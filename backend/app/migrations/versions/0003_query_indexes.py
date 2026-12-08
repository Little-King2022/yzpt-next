"""Indexes for bounded history replay and entity lookups."""

from alembic import op

revision = "0003"
down_revision = "0002"

INDEXES = {
    "ix_run_event_run_type":
        "run_event (run_id, json_extract(data, '$.\"type\"'), event_id)",
    "ix_run_event_type":
        "run_event (json_extract(data, '$.\"type\"'), event_id)",
    "ix_run_event_application":
        "run_event (event_id) WHERE json_extract(data, '$.\"type\"') NOT IN "
        "('agui', 'ui.chunk', 'text.delta', 'model.frame_pending')",
    "ix_agent_run_conversation_parent":
        "agent_run (json_extract(data, '$.\"conversation_id\"'), "
        "json_extract(data, '$.\"parent_run_id\"'))",
    "ix_agent_run_parent":
        "agent_run (json_extract(data, '$.\"parent_run_id\"'))",
    "ix_agent_run_status":
        "agent_run (json_extract(data, '$.\"status\"'))",
    "ix_entity_live_kind_created":
        "entity (kind, created_at) WHERE deleted_at IS NULL",
    "ix_entity_live_parent_kind_created":
        "entity (parent_id, kind, created_at) WHERE deleted_at IS NULL",
    "ix_entity_measurement_job":
        "entity (kind, json_extract(data, '$.\"job_id\"'), created_at, id)",
}


def upgrade() -> None:
    for name, expression in INDEXES.items():
        op.execute(f"CREATE INDEX {name} ON {expression}")


def downgrade() -> None:
    for name in reversed(INDEXES):
        op.drop_index(name)
