"""list businesses

Revision ID: 0007
Revises: 0006
Create Date: 2027-01-02
"""

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # A caller picks a business before any business is chosen, when row-level security hides
    # them all. This runs as the table owner, so it returns only what any caller may see.
    # The empty search_path stops it from being pointed at someone else's table.
    op.execute(
        """
        CREATE FUNCTION list_businesses() RETURNS TABLE (id uuid, slug text, name text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS 'SELECT id, slug, name FROM public.businesses WHERE active ORDER BY name'
        """
    )
    op.execute("REVOKE ALL ON FUNCTION list_businesses() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION list_businesses() TO ringwell_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION list_businesses()")
