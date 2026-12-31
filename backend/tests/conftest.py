"""Shared fixtures. Database tests use the separate ringwell_test database."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from factories import make_business
from ringwell.db.models import Business
from ringwell.settings import DatabaseSettings


def connect(arguments: dict[str, Any]) -> psycopg.Connection:
    try:
        return psycopg.connect(**arguments, connect_timeout=5)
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
    engine = create_engine("postgresql+psycopg://", connect_args=test_database.owner_connection())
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
