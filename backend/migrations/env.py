"""Tells Alembic how to reach the database. Migrations run as the owner role."""

from alembic import context
from sqlalchemy import Connection, create_engine, pool

from ringwell.db.models import Base
from ringwell.settings import DatabaseSettings


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline mode is not supported. Run migrations against a database.")

shared_connection = context.config.attributes.get("connection")
if shared_connection is not None:
    # Tests pass in a connection to the test database.
    run_migrations(shared_connection)
else:
    engine = create_engine(
        "postgresql+psycopg://",
        connect_args=DatabaseSettings().owner_connection(),
        poolclass=pool.NullPool,
    )
    with engine.connect() as new_connection:
        run_migrations(new_connection)
