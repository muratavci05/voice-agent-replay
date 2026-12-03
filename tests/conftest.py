import os
from collections.abc import Iterator

import pytest

from backend.replay.database import Database
from backend.replay.harness import Scenario, isolated_database, seed_scenario


@pytest.fixture(scope="session")
def database_url() -> str:
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        pytest.fail("Set TEST_DATABASE_URL to a disposable PostgreSQL database or run make test.")
    return dsn


@pytest.fixture
def database(database_url: str) -> Iterator[Database]:
    with isolated_database(database_url) as test_db:
        yield test_db


@pytest.fixture
def scenario(database: Database) -> Scenario:
    return seed_scenario(database)
