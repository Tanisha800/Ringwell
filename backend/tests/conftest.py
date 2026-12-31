"""Shared fixtures. Database tests use the separate ringwell_test database."""

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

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
