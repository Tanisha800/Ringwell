"""enable row-level security

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-31
"""

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None

# Each table, with the column that says which business a row belongs to.
BUSINESS_COLUMNS = {
    "businesses": "id",
    "services": "business_id",
    "resources": "business_id",
    "resource_services": "business_id",
    "working_hours": "business_id",
    "customers": "business_id",
    "bookings": "business_id",
}

# The business chosen for this transaction. With none chosen this is NULL, which matches
# no rows. NULLIF is needed because PostgreSQL leaves an empty string after SET LOCAL ends.
CURRENT_BUSINESS = "NULLIF(current_setting('ringwell.business_id', true), '')::uuid"


def upgrade() -> None:
    for table, column in BUSINESS_COLUMNS.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # One rule covers reading and writing, for existing rows and new values.
        op.execute(
            f"CREATE POLICY only_current_business ON {table} USING ({column} = {CURRENT_BUSINESS})"
        )


def downgrade() -> None:
    for table in BUSINESS_COLUMNS:
        op.execute(f"DROP POLICY only_current_business ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
