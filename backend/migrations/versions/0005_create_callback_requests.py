"""create callback requests

Revision ID: 0005
Revises: 0004
Create Date: 2027-01-01 23:58:59.326261
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "callback_requests",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default="open", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "phone ~ '^\\+[1-9][0-9]{6,14}$'", name=op.f("ck_callback_requests_phone_is_e164")
        ),
        sa.CheckConstraint(
            "reason = 'emergency' OR (name IS NOT NULL AND phone IS NOT NULL)",
            name=op.f("ck_callback_requests_someone_to_call"),
        ),
        sa.CheckConstraint(
            "reason IN ('caller_asked', 'business_rule', 'not_verified', 'change_too_late', 'no_answer', 'emergency')",
            name=op.f("ck_callback_requests_reason_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'done')", name=op.f("ck_callback_requests_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["business_id"], ["businesses.id"], name=op.f("fk_callback_requests_business_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_callback_requests")),
        sa.UniqueConstraint(
            "business_id", "call_id", name=op.f("uq_callback_requests_business_id_call_id")
        ),
    )

    op.execute("ALTER TABLE callback_requests ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY only_current_business ON callback_requests "
        "USING (business_id = NULLIF(current_setting('ringwell.business_id', true), '')::uuid)"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON callback_requests TO ringwell_app")


def downgrade() -> None:
    op.drop_table("callback_requests")
