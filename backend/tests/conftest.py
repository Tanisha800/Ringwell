"""Shared fixtures. Database tests use the separate ringwell_test database."""

import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.orm import Session

from desk import Desk
from factories import CONFIG, fill_business, make_business
from ringwell.config import BusinessConfig
from ringwell.db.models import Base, Business
from ringwell.db.session import Database
from ringwell.db.sync import sync_configs
from ringwell.services.call import CallState
from ringwell.settings import DatabaseSettings

# A test that waits for a lock fails after five seconds instead of hanging.
LOCK_LIMIT = {"options": "-c lock_timeout=5s"}


def connect(arguments: dict[str, Any]) -> psycopg.Connection:
    try:
        return psycopg.connect(**arguments, **LOCK_LIMIT, connect_timeout=5)
    except psycopg.OperationalError as error:
        pytest.fail(
            f"Could not connect to PostgreSQL. Run 'docker compose up -d --wait' first.\n{error}",
            pytrace=False,
        )


@pytest.fixture(scope="session")
def test_database() -> DatabaseSettings:
    return DatabaseSettings().model_copy(update={"name": "ringwell_test"})


@pytest.fixture
def owner(test_database: DatabaseSettings) -> Iterator[psycopg.Connection]:
    """A connection as the table owner. Changes are rolled back after the test."""
    connection = connect(test_database.owner_connection())
    yield connection
    connection.rollback()
    connection.close()


@pytest.fixture
def app(test_database: DatabaseSettings) -> Iterator[psycopg.Connection]:
    """A connection as the running app. Changes are rolled back after the test."""
    connection = connect(test_database.app_connection())
    yield connection
    connection.rollback()
    connection.close()


@pytest.fixture(scope="session")
def owner_engine(test_database: DatabaseSettings) -> Iterator[Engine]:
    connect(test_database.owner_connection()).close()  # Fails with a clear message.
    engine = create_engine(
        "postgresql+psycopg://", connect_args=test_database.owner_connection() | LOCK_LIMIT
    )
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def migrations(owner_engine: Engine) -> Config:
    """Rebuild the test database from its migrations, once for each test run."""
    config = Config(toml_file=Path(__file__).parents[1] / "pyproject.toml")
    with owner_engine.begin() as connection:
        name = connection.scalar(text("SELECT current_database()"))
        assert name == "ringwell_test", "Refusing to erase a database that is not for tests"
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    del config.attributes["connection"]
    return config


@pytest.fixture
def session(owner_engine: Engine, migrations: Config) -> Iterator[Session]:
    """A session as the table owner. Changes are rolled back after the test."""
    with Session(owner_engine) as session:
        yield session
        session.rollback()


@pytest.fixture
def first(session: Session) -> Business:
    return make_business(session, "first")


@pytest.fixture
def second(session: Session) -> Business:
    return make_business(session, "second")


@pytest.fixture
def delete_saved_rows(owner_engine: Engine, migrations: Config) -> Iterator[None]:
    """Clean up after a test that commits its changes."""
    yield
    with owner_engine.begin() as connection:
        # Not TRUNCATE, which would wait for every open connection that has read the table.
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())


@pytest.fixture
def saved_businesses(owner_engine: Engine, delete_saved_rows: None) -> list[uuid.UUID]:
    """Two businesses with a row in every table, saved so that other connections see them."""
    with Session(owner_engine) as session:
        ids = [fill_business(session, slug).id for slug in ("saved-one", "saved-two")]
        session.commit()
    return ids


@pytest.fixture
async def database(test_database: DatabaseSettings) -> AsyncIterator[Database]:
    """The app's own database access, pointed at the test database."""
    database = Database(test_database)
    yield database
    await database.close()


@pytest.fixture
def save_config(owner_engine: Engine, delete_saved_rows: None) -> Callable[..., uuid.UUID]:
    """Save a config, as sync does, and return the business's ID."""

    def save(content: dict[str, Any], *others: dict[str, Any]) -> uuid.UUID:
        configs = [BusinessConfig.model_validate(item) for item in (content, *others)]
        with Session(owner_engine) as session, session.begin():
            sync_configs(session, configs)
            slug = configs[0].business.slug
            return session.scalars(select(Business.id).where(Business.slug == slug)).one()

    return save


@pytest.fixture
async def desk(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine
) -> AsyncIterator[Desk]:
    desk = Desk(database, save_config(CONFIG), owner_engine)
    yield desk
    await desk.finish_saving()


@pytest.fixture
async def call(desk: Desk) -> CallState:
    return await desk.new_call(caller_turns=1)
