"""create calls

Revision ID: 0006
Revises: 0005
Create Date: 2027-01-02 00:17:03.277694
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "calls",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.CheckConstraint("channel IN ('text', 'voice')", name=op.f("ck_calls_channel_valid")),
        sa.CheckConstraint(
            "outcome IN ('booked', 'moved', 'cancelled', 'callback', 'emergency', 'no_change')",
            name=op.f("ck_calls_outcome_valid"),
        ),
        sa.CheckConstraint(
            "(ended_at IS NULL) = (outcome IS NULL)", name=op.f("ck_calls_ended_with_an_outcome")
        ),
        sa.CheckConstraint("ended_at >= started_at", name=op.f("ck_calls_ends_after_it_starts")),
        sa.ForeignKeyConstraint(
            ["business_id"], ["businesses.id"], name=op.f("fk_calls_business_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calls")),
        sa.UniqueConstraint("business_id", "id", name=op.f("uq_calls_business_id_id")),
    )
    op.create_index(
        op.f("ix_calls_business_id_started_at"),
        "calls",
        ["business_id", "started_at"],
        unique=False,
    )
    op.create_table(
        "tool_calls",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("arguments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint("duration_ms >= 0", name=op.f("ck_tool_calls_duration_not_negative")),
        sa.ForeignKeyConstraint(
            ["business_id", "call_id"],
            ["calls.business_id", "calls.id"],
            name=op.f("fk_tool_calls_business_id_call_id"),
        ),
        sa.ForeignKeyConstraint(
            ["business_id"], ["businesses.id"], name=op.f("fk_tool_calls_business_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_calls")),
        sa.UniqueConstraint(
            "business_id",
            "call_id",
            "position",
            name=op.f("uq_tool_calls_business_id_call_id_position"),
        ),
    )
    op.create_table(
        "transcript_turns",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("said_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "speaker IN ('caller', 'agent')", name=op.f("ck_transcript_turns_speaker_valid")
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "call_id"],
            ["calls.business_id", "calls.id"],
            name=op.f("fk_transcript_turns_business_id_call_id"),
        ),
        sa.ForeignKeyConstraint(
            ["business_id"], ["businesses.id"], name=op.f("fk_transcript_turns_business_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_turns")),
        sa.UniqueConstraint(
            "business_id",
            "call_id",
            "position",
            name=op.f("uq_transcript_turns_business_id_call_id_position"),
        ),
    )
    op.create_foreign_key(
        op.f("fk_callback_requests_business_id_call_id"),
        "callback_requests",
        "calls",
        ["business_id", "call_id"],
        ["business_id", "id"],
    )
    op.create_foreign_key(
        op.f("fk_pending_actions_business_id_call_id"),
        "pending_actions",
        "calls",
        ["business_id", "call_id"],
        ["business_id", "id"],
    )

    for table in ("calls", "transcript_turns", "tool_calls"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY only_current_business ON {table} "
            "USING (business_id = NULLIF(current_setting('ringwell.business_id', true), '')::uuid)"
        )
    # What was said and done is never edited. A call is updated once, when it ends.
    op.execute("GRANT SELECT, INSERT, UPDATE ON calls TO ringwell_app")
    op.execute("GRANT SELECT, INSERT ON transcript_turns, tool_calls TO ringwell_app")


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_pending_actions_business_id_call_id"), "pending_actions", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_callback_requests_business_id_call_id"), "callback_requests", type_="foreignkey"
    )
    op.drop_table("transcript_turns")
    op.drop_table("tool_calls")
    op.drop_index(op.f("ix_calls_business_id_started_at"), table_name="calls")
    op.drop_table("calls")
