import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from backend.replay.api import create_app
from backend.replay.contracts import CommittedOperation, ReplayError
from backend.replay.database import Database
from backend.replay.harness import BOOKING_CODE, NEW_START, ORIGINAL_START, Scenario, seed_scenario


def _snapshot(database: Database, run_id: UUID) -> dict:
    # Read committed state on a new SQL connection, independently of the HTTP service.
    with database.connect() as conn:
        row = conn.execute(
            """
            SELECT starts_at, revision,
                   (SELECT count(*) FROM operations WHERE run_id = bookings.run_id)
                       AS operation_rows,
                   (SELECT count(*) FROM observed_booking_writes
                    WHERE run_id = bookings.run_id AND booking_code = bookings.code)
                       AS booking_updates
            FROM bookings WHERE run_id = %s AND code = %s
            """,
            (run_id, BOOKING_CODE),
        ).fetchone()
    assert row is not None
    return row


def _assert_committed(snapshot: dict) -> None:
    assert snapshot == {
        "starts_at": datetime.fromisoformat(NEW_START),
        "revision": 2,
        "operation_rows": 1,
        "booking_updates": 1,
    }


def _assert_error(response: Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json() == {"detail": {"code": code}}


def test_normal_confirmation(database: Database, scenario: Scenario) -> None:
    with TestClient(create_app(database)) as client:
        response = client.post(
            scenario.confirm_url, json=scenario.request, headers=scenario.headers
        )
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json() == {
            "status": "committed",
            "operation_id": str(scenario.operation_id),
            "booking_code": BOOKING_CODE,
            "previous_start_at": ORIGINAL_START,
            "new_start_at": NEW_START,
            "booking_revision": 2,
        }
        status = client.get(scenario.status_url, headers=scenario.headers)
        assert status.status_code == 200
        assert status.json() == response.json()
    _assert_committed(_snapshot(database, scenario.run_id))


def test_post_commit_504_and_safe_retry(database: Database, scenario: Scenario) -> None:
    before = _snapshot(database, scenario.run_id)
    assert before == {
        "starts_at": datetime.fromisoformat(ORIGINAL_START),
        "revision": 1,
        "operation_rows": 0,
        "booking_updates": 0,
    }
    observed_at_fault: list[dict] = []

    def lose_success_response(operation: CommittedOperation) -> None:
        assert operation.operation_id == scenario.operation_id
        # A separate connection must see the write *at* the fault boundary.
        snapshot = _snapshot(database, scenario.run_id)
        _assert_committed(snapshot)
        observed_at_fault.append(snapshot)
        raise ReplayError("response_timeout")

    with TestClient(create_app(database, after_commit=lose_success_response)) as client:
        lost = client.post(scenario.confirm_url, json=scenario.request, headers=scenario.headers)
        _assert_error(lost, 504, "response_timeout")
        after_timeout = _snapshot(database, scenario.run_id)
        _assert_committed(after_timeout)

        status = client.get(scenario.status_url, headers=scenario.headers)
        assert status.status_code == 200
        assert status.json()["status"] == "committed"
        assert status.json()["operation_id"] == str(scenario.operation_id)
        # The same operation can be safely retried through a new app instance.
        with TestClient(create_app(database, after_commit=lose_success_response)) as reopened:
            retry = reopened.post(
                scenario.confirm_url, json=scenario.request, headers=scenario.headers
            )
        assert retry.status_code == 200, retry.text
        assert retry.json() == status.json()

    after_retry = _snapshot(database, scenario.run_id)
    assert len(observed_at_fault) == 1
    assert after_retry == after_timeout == observed_at_fault[0]
    with database.connect() as conn:
        server = conn.execute("SHOW server_version").fetchone()
    assert server is not None
    print()
    print(
        json.dumps(
            {
                "mode": "offline-fixture",
                "scenario": "post-commit-504",
                "booking_code": BOOKING_CODE,
                "postgres": server["server_version"],
                "run_id": str(scenario.run_id),
                "operation_id": str(scenario.operation_id),
                "confirm_http": lost.status_code,
                "status_http": status.status_code,
                "operation_status": status.json()["status"],
                "retry_http": retry.status_code,
                "before": before,
                "at_504": observed_at_fault[0],
                "after_retry": after_retry,
            },
            default=datetime.isoformat,
            sort_keys=True,
        )
    )


@pytest.mark.parametrize("changed", ["timestamp", "approval", "proposal"])
def test_same_operation_id_with_different_content_is_conflict(
    database: Database,
    scenario: Scenario,
    changed: str,
) -> None:
    request = scenario.request
    url = scenario.confirm_url
    if changed == "timestamp":
        request["new_start_at"] = "2035-09-18T12:00:00Z"
    elif changed == "approval":
        request["approval_id"] = str(uuid4())
    else:
        url = url.replace(str(scenario.proposal_id), str(uuid4()))
    with TestClient(create_app(database)) as client:
        original = client.post(
            scenario.confirm_url, json=scenario.request, headers=scenario.headers
        )
        assert original.status_code == 200, original.text
        conflict = client.post(url, json=request, headers=scenario.headers)
        _assert_error(conflict, 409, "idempotency_conflict")
        assert client.get(scenario.status_url, headers=scenario.headers).json() == original.json()
    _assert_committed(_snapshot(database, scenario.run_id))


def test_same_instant_matches_and_approval_cannot_start_a_second_operation(
    database: Database,
    scenario: Scenario,
) -> None:
    with TestClient(create_app(database)) as client:
        original = client.post(
            scenario.confirm_url, json=scenario.request, headers=scenario.headers
        )
        assert original.status_code == 200, original.text
        same_instant = scenario.request | {"new_start_at": "2035-09-18T13:00:00+02:00"}
        retry = client.post(scenario.confirm_url, json=same_instant, headers=scenario.headers)
        assert retry.status_code == 200, retry.text
        assert retry.json() == original.json()
        second_operation = scenario.request | {"operation_id": str(uuid4())}
        consumed = client.post(
            scenario.confirm_url, json=second_operation, headers=scenario.headers
        )
        _assert_error(consumed, 409, "approval_consumed")
        with database.connect() as conn:
            conn.execute(
                "UPDATE proposals SET expires_at = clock_timestamp() WHERE run_id = %s",
                (scenario.run_id,),
            )
        after_expiry = client.post(
            scenario.confirm_url, json=scenario.request, headers=scenario.headers
        )
        assert after_expiry.status_code == 200
        assert after_expiry.json() == original.json()
    _assert_committed(_snapshot(database, scenario.run_id))


def test_rollback_when_operation_record_cannot_be_written(
    database: Database,
    scenario: Scenario,
) -> None:
    before = _snapshot(database, scenario.run_id)
    with database.connect() as conn:
        conn.execute("""
            CREATE FUNCTION reject_operation() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'fixture rejects operation insert' USING ERRCODE = '23514';
            END;
            $$;
            CREATE TRIGGER reject_operation BEFORE INSERT ON operations
            FOR EACH ROW EXECUTE FUNCTION reject_operation();
        """)

    with TestClient(create_app(database), raise_server_exceptions=False) as client:
        failed = client.post(scenario.confirm_url, json=scenario.request, headers=scenario.headers)
        assert failed.status_code == 500, failed.text
        assert _snapshot(database, scenario.run_id) == before
        unknown = client.get(scenario.status_url, headers=scenario.headers)
        assert unknown.status_code == 202
        assert unknown.json() == {
            "status": "unconfirmed",
            "operation_id": str(scenario.operation_id),
        }

        with database.connect() as conn:
            conn.execute("DROP TRIGGER reject_operation ON operations")
        retry = client.post(scenario.confirm_url, json=scenario.request, headers=scenario.headers)
        assert retry.status_code == 200, retry.text
    _assert_committed(_snapshot(database, scenario.run_id))


def test_run_credentials_isolate_operations_and_approvals(
    database: Database,
    scenario: Scenario,
) -> None:
    other = seed_scenario(database)
    with TestClient(create_app(database)) as client:
        missing = client.get(scenario.status_url)
        _assert_error(missing, 401, "authentication_required")
        assert missing.headers["WWW-Authenticate"] == "Bearer"

        committed = client.post(
            scenario.confirm_url,
            json=scenario.request,
            headers=scenario.headers,
        )
        assert committed.status_code == 200, committed.text
        _assert_error(
            client.get(scenario.status_url, headers=other.headers),
            404,
            "run_not_found",
        )
        _assert_error(
            client.post(scenario.confirm_url, json=scenario.request, headers=other.headers),
            404,
            "run_not_found",
        )
        _assert_error(
            client.post(other.confirm_url, json=scenario.request, headers=other.headers),
            403,
            "approval_invalid",
        )
        foreign_id = f"/runs/{other.run_id}/operations/{scenario.operation_id}"
        absent = client.get(foreign_id, headers=other.headers)
        assert absent.status_code == 202
        assert absent.json()["status"] == "unconfirmed"
    assert _snapshot(database, other.run_id)["booking_updates"] == 0
    _assert_committed(_snapshot(database, scenario.run_id))


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        ("UPDATE runs SET proposal_version = 2 WHERE id = %s", "proposal_stale"),
        ("UPDATE proposals SET expires_at = clock_timestamp() WHERE run_id = %s", "proposal_stale"),
        ("UPDATE bookings SET revision = 2 WHERE run_id = %s", "booking_changed"),
    ],
)
def test_confirmation_rechecks_locked_state(
    database: Database,
    scenario: Scenario,
    statement: str,
    error: str,
) -> None:
    with database.connect() as conn:
        conn.execute(statement, (scenario.run_id,))
    before = _snapshot(database, scenario.run_id)
    with TestClient(create_app(database)) as client:
        response = client.post(
            scenario.confirm_url, json=scenario.request, headers=scenario.headers
        )
        _assert_error(response, 409, error)
    assert _snapshot(database, scenario.run_id) == before


@pytest.mark.parametrize(
    "value",
    [
        2073726000,
        "2073726000",
        "2035-09-18T11:00:00",
        "2035-09-18T11:00:00.0000001Z",
        "2035-02-31T11:00:00Z",
        "0001-01-01T00:00:00+01:00",
    ],
)
def test_invalid_time_cannot_write(
    database: Database, scenario: Scenario, value: str | int
) -> None:
    with TestClient(create_app(database)) as client:
        request = scenario.request | {"new_start_at": value}
        response = client.post(scenario.confirm_url, json=request, headers=scenario.headers)
        assert response.status_code == 422, response.text
    assert _snapshot(database, scenario.run_id)["booking_updates"] == 0


def test_database_unavailable_is_unconfirmed_error(database: Database, scenario: Scenario) -> None:
    unavailable = Database(make_conninfo(database.dsn, dbname=f"replay_missing_{uuid4().hex}"))
    with TestClient(create_app(unavailable)) as client:
        response = client.get(scenario.status_url, headers=scenario.headers)
        _assert_error(response, 503, "database_unavailable")


def test_concurrent_retries_serialize_on_postgres(database: Database, scenario: Scenario) -> None:
    app = create_app(database)
    barrier = Barrier(2, timeout=5)

    def confirm() -> Response:
        with TestClient(app) as client:
            barrier.wait()
            return client.post(
                scenario.confirm_url, json=scenario.request, headers=scenario.headers
            )

    with ThreadPoolExecutor(max_workers=2) as pool, database.connect() as gate:
        # Hold the same run lock until PostgreSQL has observed both requests waiting for it.
        gate.execute("SELECT id FROM runs WHERE id = %s FOR UPDATE", (scenario.run_id,))
        attempts = [pool.submit(confirm) for _ in range(2)]
        try:
            _wait_for_waiters(database)
        finally:
            gate.rollback()
        first, second = [future.result(timeout=10) for future in attempts]

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    _assert_committed(_snapshot(database, scenario.run_id))


def _wait_for_waiters(database: Database) -> None:
    application_name = conninfo_to_dict(database.dsn)["application_name"]
    deadline = monotonic() + 5
    with database.connect() as conn:
        conn.autocommit = True
        while monotonic() < deadline:
            row = conn.execute(
                """
                SELECT count(*) AS waiting FROM pg_stat_activity
                WHERE application_name = %s AND wait_event_type = 'Lock'
                  AND query LIKE 'SELECT session_id, proposal_version FROM runs%%'
                """,
                (application_name,),
            ).fetchone()
            assert row is not None
            if row["waiting"] == 2:
                return
            sleep(0.02)
    pytest.fail("PostgreSQL did not observe both confirmations waiting for the run lock")
