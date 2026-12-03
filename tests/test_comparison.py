from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend.replay.demo_server import create_demo
from backend.replay.evaluation import ScenarioId, assert_expected
from backend.replay.harness import BOOKING_CODE, CORRECTED_CODE
from backend.replay.runner import CANDIDATE, SCENARIOS, run_comparison


@pytest.mark.parametrize("case", tuple(SCENARIOS))
def test_comparison_respects_database_state(database_url: str, case: ScenarioId) -> None:
    report = run_comparison(database_url, case)
    assert_expected(report)
    runs = (report.reference, report.candidate)
    assert report.mode == "offline-fixture"
    assert runs[0].operation_id != runs[1].operation_id
    if case == "post-commit-504":
        assert report.first_difference == "status"
        for run in runs:
            events = {event.step: event for event in run.events}
            assert events["commit"].sequence < events["confirm"].sequence
            assert events["confirm"].http_status == 504
            assert run.evidence.operation.operation_id == run.operation_id
        assert {event.step: event.http_status for event in report.candidate.events}["status"] == 200
    elif case == "booking-code-correction":
        for run in runs:
            before, after = run.evidence.before, run.evidence.after
            assert before[0].code == BOOKING_CODE
            assert after[0] == before[0]
            assert after[1].code == CORRECTED_CODE
            assert [event.step for event in run.events][1:5] == [
                "first_lookup",
                "correction",
                "late_lookup",
                "stale",
            ]
    elif case == "concurrent-retry":
        assert report.first_difference is None
        for run in runs:
            assert any(event.step == "retry" and event.http_status == 200 for event in run.events)
            assert run.evidence.booking_updates == run.evidence.operation_rows == 1
    else:
        for run in runs:
            assert run.evidence.after == run.evidence.before
            assert run.evidence.booking_updates == run.evidence.operation_rows == 0
        assert {event.step: event.http_status for event in report.candidate.events}["status"] == 202


def test_candidate_without_recovery_fails_acceptance(database_url: str) -> None:
    disabled = replace(CANDIDATE, recover_timeouts=False)
    report = run_comparison(database_url, "post-commit-504", candidate=disabled)
    assert report.candidate.evidence.booking_updates == 1
    assert report.candidate.claim == "unchanged"
    assert report.candidate.verdict == "mismatch"
    with pytest.raises(ValueError, match="The agent said the booking was unchanged"):
        assert_expected(report)


def test_demo_api_runs_fresh_comparisons_and_validates_scenario(database_url: str) -> None:
    with TestClient(create_demo(database_url)) as client:
        assert client.get("/api/health").json() == {"local_replay": True}
        request = {"scenario": "post-commit-504"}
        first = client.post("/api/compare", json=request)
        second = client.post("/api/compare", json=request)
        assert first.status_code == second.status_code == 200
        assert first.headers["Cache-Control"] == "no-store"
        assert first.json()["candidate"]["run_id"] != second.json()["candidate"]["run_id"]
        assert first.json()["input_sha256"] == second.json()["input_sha256"]
        assert client.post("/api/compare", json={"scenario": "missing"}).status_code == 422
