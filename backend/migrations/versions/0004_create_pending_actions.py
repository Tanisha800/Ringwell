"""create pending actions

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-31 20:02:16.799687
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Needed first, because pending_actions refers to it.
    op.create_unique_constraint(
        op.f("uq_bookings_business_id_id"), "bookings", ["business_id", "id"]
    )
    op.create_table(
        "pending_actions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("prepared_at_turn", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("booking_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('create', 'reschedule', 'cancel')",
            name=op.f("ck_pending_actions_action_valid"),
        ),
        sa.CheckConstraint(
            "used_at IS NULL OR booking_id IS NOT NULL",
            name=op.f("ck_pending_actions_used_action_has_a_booking"),
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "booking_id"],
            ["bookings.business_id", "bookings.id"],
            name=op.f("fk_pending_actions_business_id_booking_id"),
        ),
        sa.ForeignKeyConstraint(
            ["business_id"], ["businesses.id"], name=op.f("fk_pending_actions_business_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pending_actions")),
    )
    op.create_index(
        op.f("ix_pending_actions_business_id_call_id"),
        "pending_actions",
        ["business_id", "call_id"],
        unique=False,
    )

    op.execute("ALTER TABLE pending_actions ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY only_current_business ON pending_actions "
        "USING (business_id = NULLIF(current_setting('ringwell.business_id', true), '')::uuid)"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON pending_actions TO ringwell_app")


def downgrade() -> None:
    op.drop_index(op.f("ix_pending_actions_business_id_call_id"), table_name="pending_actions")
    op.drop_table("pending_actions")
    op.drop_constraint(op.f("uq_bookings_business_id_id"), "bookings", type_="unique")
