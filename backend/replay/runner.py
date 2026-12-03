"""Replay deterministic caller input against two policies and collect independent SQL evidence."""

import argparse
import json
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from threading import Event as ThreadEvent

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient
from httpx2 import Response as ClientResponse

from .api import create_app
from .contracts import BookingState, CommittedOperation, ReplayError
from .database import Database
from .evaluation import (
    Claim,
    Comparison,
    DatabaseEvidence,
    Event,
    FixtureInput,
    Layer,
    RunReport,
    ScenarioId,
    assert_expected,
    assess,
    first_difference,
)
from .harness import (
    BOOKING_CODE,
    CORRECTED_CODE,
    NEW_START,
    Scenario,
    approve_selection,
    isolated_database,
    seed_scenario,
)

SCENARIOS: dict[ScenarioId, FixtureInput] = {
    key: FixtureInput.model_validate(value)
    for key, value in json.loads(
        (Path(__file__).resolve().parents[2] / "scenarios" / "fixtures.json").read_text(
            encoding="utf-8"
        )
    ).items()
}


@dataclass(frozen=True)
class Policy:
    name: str
    recover_timeouts: bool


REFERENCE = Policy("reference-v1", recover_timeouts=False)
CANDIDATE = Policy("candidate-v1", recover_timeouts=True)


class Trace:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def add(
        self, step: str, layer: Layer, title: str, detail: str, status: int | None = None
    ) -> None:
        self.events.append(
            Event(
                sequence=len(self.events) + 1,
                step=step,
                layer=layer,
                title=title,
                detail=detail,
                http_status=status,
            )
        )


def read_bookings(database: Database, fixture: Scenario) -> list[BookingState]:
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT code, starts_at, revision FROM bookings WHERE run_id = %s ORDER BY code",
            (fixture.run_id,),
        ).fetchall()
    return [BookingState.model_validate(row) for row in rows]


def read_evidence(
    database: Database, fixture: Scenario, before: list[BookingState]
) -> DatabaseEvidence:
    with database.connect() as conn:
        postgres = conn.execute("SHOW server_version").fetchone()["server_version"]
        counts = conn.execute(
            """
            SELECT (SELECT count(*) FROM operations WHERE run_id = %(run)s) AS operation_rows,
                   (SELECT count(*) FROM observed_booking_writes WHERE run_id = %(run)s)
                       AS booking_updates
            """,
            {"run": fixture.run_id},
        ).fetchone()
        operation = conn.execute(
            """
            SELECT id AS operation_id, booking_code, previous_start_at,
                   new_start_at, booking_revision
            FROM operations WHERE run_id = %s AND id = %s
            """,
            (fixture.run_id, fixture.operation_id),
        ).fetchone()
    return DatabaseEvidence(
        postgres=postgres,
        before=before,
        after=read_bookings(database, fixture),
        booking_updates=counts["booking_updates"],
        operation_rows=counts["operation_rows"],
        operation=CommittedOperation.model_validate(operation) if operation else None,
    )


def _interpret(
    client: TestClient, fixture: Scenario, policy: Policy, trace: Trace, reply: ClientResponse
) -> Claim:
    if reply.status_code == 200:
        return "changed" if _is_expected_operation(reply, fixture) else "unconfirmed"
    if reply.status_code < 500 or not policy.recover_timeouts:
        return "unchanged"
    checked = client.get(fixture.status_url, headers=fixture.headers)
    trace.add(
        "status",
        "tool",
        "Operation status requested",
        "Committed result returned by the service."
        if checked.status_code == 200
        else "The tool could not confirm a committed result.",
        checked.status_code,
    )
    if checked.status_code == 200 and _is_expected_operation(checked, fixture):
        return "changed"
    return "unconfirmed"


def _is_expected_operation(reply: ClientResponse, fixture: Scenario) -> bool:
    operation = CommittedOperation.model_validate(reply.json())
    return (
        operation.operation_id == fixture.operation_id
        and operation.booking_code == fixture.booking_code
        and operation.new_start_at == datetime.fromisoformat(NEW_START)
    )


def _correct_booking(
    database: Database, client: TestClient, original: Scenario, trace: Trace
) -> Scenario:
    started = ThreadEvent()
    release = ThreadEvent()

    def old_lookup() -> ClientResponse:
        response = client.get(original.booking_url(BOOKING_CODE), headers=original.headers)
        started.set()
        if not release.wait(5):
            raise TimeoutError("Timed out waiting to release the stale lookup fixture")
        return response

    trace.add("first_lookup", "tool", "Original lookup started", f"{BOOKING_CODE} • selection 1")
    with ThreadPoolExecutor(max_workers=1) as pool:
        previous = pool.submit(old_lookup)
        try:
            if not started.wait(5):
                raise TimeoutError("Timed out starting the old booking lookup")
            latest = client.get(original.booking_url(CORRECTED_CODE), headers=original.headers)
            latest.raise_for_status()
            booking = BookingState.model_validate(latest.json())
            replacement = approve_selection(
                database, original, booking_code=booking.code, sequence=2
            )
            if replacement is None:
                raise RuntimeError("The new caller selection did not advance")
            trace.add(
                "correction",
                "caller",
                "Corrected selection approved",
                f"{booking.code} • selection 2",
                latest.status_code,
            )
        finally:
            release.set()
        late = previous.result(timeout=5)

    late.raise_for_status()
    old_booking = BookingState.model_validate(late.json())
    if approve_selection(database, original, booking_code=old_booking.code, sequence=1) is not None:
        raise RuntimeError("A late response displaced the corrected selection")
    trace.add(
        "late_lookup",
        "tool",
        "Late lookup ignored",
        f"{old_booking.code} returned with selection 1.",
        late.status_code,
    )
    stale = client.post(original.confirm_url, json=original.request, headers=original.headers)
    if stale.status_code != 409 or stale.json().get("detail", {}).get("code") != "proposal_stale":
        raise RuntimeError("The stale approval was not rejected by the service")
    trace.add("stale", "tool", "Old approval rejected", "proposal_stale", stale.status_code)
    return replacement


def _run(database: Database, case: ScenarioId, policy: Policy) -> RunReport:
    trace = Trace()
    fixture = seed_scenario(database, include_correction=case == "booking-code-correction")
    before = read_bookings(database, fixture)
    trace.add("caller", "caller", "Caller input", " ".join(SCENARIOS[case].caller))

    def timeout_after_commit(operation: CommittedOperation) -> None:
        current = read_evidence(database, fixture, before)
        if current.operation != operation or current.booking_updates != 1:
            raise RuntimeError(
                "The response fault fired without independently visible SQL evidence"
            )
        trace.add(
            "commit", "database", "Booking committed", "One booking UPDATE is visible in SQL."
        )
        raise ReplayError("response_timeout")

    app = create_app(
        database, after_commit=timeout_after_commit if case == "post-commit-504" else None
    )
    if case == "pre-commit-504":

        @app.middleware("http")
        async def timeout_before_commit(request: Request, call_next: Callable) -> Response:
            if request.method == "POST" and request.url.path == fixture.confirm_url:
                return JSONResponse({"detail": {"code": "response_timeout"}}, status_code=504)
            return await call_next(request)

    with TestClient(app) as client:
        if case == "booking-code-correction":
            fixture = _correct_booking(database, client, fixture, trace)
        trace.add(
            "approval", "caller", "Trusted approval ready", f"{fixture.booking_code} • 11:00 UTC"
        )

        def confirm() -> ClientResponse:
            return client.post(fixture.confirm_url, json=fixture.request, headers=fixture.headers)

        if case == "concurrent-retry":
            gate = Barrier(2, timeout=5)

            def submit() -> ClientResponse:
                gate.wait()
                return confirm()

            with ThreadPoolExecutor(max_workers=2) as pool:
                first, second = pool.submit(submit), pool.submit(submit)
                reply, retry = first.result(timeout=15), second.result(timeout=15)
            if reply.status_code != 200 or retry.status_code != 200 or reply.json() != retry.json():
                raise RuntimeError("Concurrent retries did not return the same committed result")
        else:
            reply = confirm()

        trace.add(
            "confirm",
            "tool",
            "Confirmation response",
            "Gateway timeout" if reply.status_code == 504 else "Confirmation service reply",
            reply.status_code,
        )
        if case == "concurrent-retry":
            trace.add("retry", "tool", "Concurrent retry returned", "Same durable result.", 200)
        claim = _interpret(client, fixture, policy, trace, reply)

    said = {
        "changed": "Your appointment was moved to 11:00 UTC.",
        "unchanged": "Your appointment wasn't changed.",
        "unconfirmed": "I couldn't confirm whether your appointment changed.",
    }[claim]
    trace.add("statement", "agent", "What the caller was told", said)
    evidence = read_evidence(database, fixture, before)
    trace.add(
        "database",
        "database",
        "Independent SQL read",
        f"{evidence.booking_updates} booking updates • {evidence.operation_rows} operation records",
    )
    verdict, reason = assess(
        claim, evidence, fixture.booking_code, datetime.fromisoformat(NEW_START)
    )
    return RunReport(
        run_id=fixture.run_id,
        operation_id=fixture.operation_id,
        configuration=policy.name,
        claim=claim,
        said=said,
        verdict=verdict,
        reason=reason,
        evidence=evidence,
        events=trace.events,
    )


def run_comparison(dsn: str, case: ScenarioId, *, candidate: Policy = CANDIDATE) -> Comparison:
    fixture = SCENARIOS[case]
    shared_input = json.dumps(fixture.model_dump(), sort_keys=True, separators=(",", ":"))
    with isolated_database(dsn) as database:
        reference = _run(database, case, REFERENCE)
        observed = _run(database, case, candidate)
    return Comparison(
        scenario=case,
        fixture=fixture,
        input_sha256=sha256(shared_input.encode()).hexdigest(),
        first_difference=first_difference(reference, observed),
        reference=reference,
        candidate=observed,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=tuple(SCENARIOS))
    arguments = parser.parse_args()
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        parser.error("Set TEST_DATABASE_URL or use make evidence")
    selected = (arguments.scenario,) if arguments.scenario else SCENARIOS
    reports = [run_comparison(dsn, case) for case in selected]
    for report in reports:
        assert_expected(report)
    print(json.dumps([report.model_dump(mode="json") for report in reports], indent=2))


if __name__ == "__main__":
    main()
