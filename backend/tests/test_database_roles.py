"""Checks that the app role is too weak to get around the database's rules."""

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege


def test_app_role_has_no_special_powers(app: psycopg.Connection):
    powers = app.execute(
        """
        SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
        FROM pg_roles WHERE rolname = current_user
        """
    ).fetchone()

    assert powers == (False, False, False, False)


def test_app_role_belongs_to_no_other_role(app: psycopg.Connection):
    memberships = app.execute(
        "SELECT count(*) FROM pg_auth_members WHERE member = current_user::regrole"
    ).fetchone()

    assert memberships == (0,)


def test_owner_role_owns_both_databases(app: psycopg.Connection):
    owners = app.execute(
        """
        SELECT datname, pg_get_userbyid(datdba) FROM pg_database
        WHERE datname IN ('ringwell', 'ringwell_test') ORDER BY datname
        """
    ).fetchall()

    assert owners == [("ringwell", "ringwell_owner"), ("ringwell_test", "ringwell_owner")]


def test_app_role_cannot_create_tables(app: psycopg.Connection):
    with pytest.raises(InsufficientPrivilege):
        app.execute("CREATE TABLE not_allowed (id int)")


@pytest.fixture
def owned_table(owner: psycopg.Connection):
    """A committed table, because the app connection cannot see uncommitted ones."""
    owner.execute("DROP TABLE IF EXISTS role_check")
    owner.execute("CREATE TABLE role_check (id int)")
    owner.execute("ALTER TABLE role_check ENABLE ROW LEVEL SECURITY")
    owner.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON role_check TO ringwell_app")
    owner.commit()
    yield "role_check"
    owner.rollback()
    owner.execute("DROP TABLE role_check")
    owner.commit()


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE role_check DISABLE ROW LEVEL SECURITY",
        "CREATE POLICY allow_all ON role_check USING (true)",
        "DROP TABLE role_check",
    ],
)
def test_app_role_cannot_change_tables_it_can_use(
    app: psycopg.Connection, owned_table: str, statement: str
):
    app.execute(f"SELECT * FROM {owned_table}")

    with pytest.raises(InsufficientPrivilege):
        app.execute(statement)
    # Release the lock so the fixture can drop the table.
    app.rollback()


def test_owner_can_enable_the_extension_bookings_will_need(owner: psycopg.Connection):
    owner.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
