"""create call passes

Revision ID: 0008
Revises: 0007
Create Date: 2027-01-02
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "call_passes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("visitor", sa.Text(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["business_id"], ["businesses.id"], name=op.f("fk_call_passes_business_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_call_passes")),
    )
    op.create_index(op.f("ix_call_passes_issued_at"), "call_passes", ["issued_at"])
    op.execute("ALTER TABLE call_passes ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY only_current_business ON call_passes "
        "USING (business_id = NULLIF(current_setting('ringwell.business_id', true), '')::uuid)"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON call_passes TO ringwell_app")

    # The limits cover all businesses together, but row-level security shows only one. This
    # runs as the table owner, so it does not say which business was called.
    op.execute(
        """
        CREATE FUNCTION recent_call_passes(since timestamptz) RETURNS TABLE
            (visitor text, issued_at timestamptz, answered_at timestamptz, ended_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS 'SELECT visitor, issued_at, answered_at, ended_at FROM public.call_passes
            WHERE issued_at > since'
        """
    )
    op.execute("REVOKE ALL ON FUNCTION recent_call_passes(timestamptz) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION recent_call_passes(timestamptz) TO ringwell_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION recent_call_passes(timestamptz)")
    op.drop_table("call_passes")
