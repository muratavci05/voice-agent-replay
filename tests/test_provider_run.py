import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from backend.replay.api import create_app
from backend.replay.contracts import CommittedOperation, ReplayError
from backend.replay.database import Database
from backend.replay.elevenlabs_contract import CallerClip, ClientToolCall, ProviderTrace
from backend.replay.elevenlabs_transport import check_signing, signed_url
from backend.replay.harness import Scenario
from backend.replay.provider_rehearsal import run_rehearsal
from backend.replay.provider_run import (
    CONFIRM_TOOL,
    STATUS_TOOL,
    BoundTools,
    Role,
    _provider_verdict,
)
from backend.replay.runner import SCENARIOS, read_bookings, read_evidence


def test_provider_rehearsal_uses_loopback_and_real_postgres(database_url: str) -> None:
    report = run_rehearsal(database_url)
    assert report.mode == "provider-contract-fixture"
    assert report.outcome == "expected_comparison"
    reference, candidate = report.reference, report.candidate
    assert reference.run_id != candidate.run_id
    assert reference.operation_id != candidate.operation_id
    assert reference.conversation_sha256 != candidate.conversation_sha256
    assert reference.recognized_claim == "unchanged"
    assert candidate.recognized_claim == "changed"
    assert reference.sent_pcm_sha256 == candidate.sent_pcm_sha256 == report.input_pcm_sha256
    assert [tool.local_http for tool in reference.tools] == [504]
    assert [tool.local_http for tool in candidate.tools] == [504, 200]
    for run in (reference, candidate):
        assert run.evidence.operation.operation_id == run.operation_id
        assert run.evidence.booking_updates == run.evidence.operation_rows == 1
        assert run.audio_events_received == 2
        assert run.pongs_sent == 2
    payload = report.model_dump_json()
    assert "fixture-candidate" not in payload
    assert "Your appointment" not in payload


def test_provider_candidate_fails_when_it_skips_the_status_request(database_url: str) -> None:
    report = run_rehearsal(database_url, recover=False)
    assert report.outcome == "unexpected_behavior"
    assert report.candidate.evidence.booking_updates == 1
    assert report.candidate.verdict == "mismatch"
    assert (
        report.candidate.reason == "The candidate claimed success without a verified status lookup."
    )


def test_recognized_rejection_cannot_write_the_booking(database_url: str) -> None:
    scripts = SCENARIOS["post-commit-504"].caller
    received = {}

    def recognize(role: Role, turn: int, clip: CallerClip) -> str:
        received[role, turn] = clip.digest
        if role == "candidate" and turn == 2:
            return "No, I do not confirm the change."
        return scripts[turn - 1]

    report = run_rehearsal(database_url, recognize=recognize)
    assert report.mode == "offline-voice-rehearsal"
    assert report.outcome == "inconclusive"
    assert [received[role, turn] for role in ("reference", "candidate") for turn in (1, 2)] == [
        *report.input_pcm_sha256,
        *report.input_pcm_sha256,
    ]
    assert report.reference.evidence.booking_updates == 1
    candidate = report.candidate
    assert candidate.evidence.before == candidate.evidence.after
    assert candidate.evidence.booking_updates == candidate.evidence.operation_rows == 0
    assert candidate.recognized_claim == "unconfirmed"
    assert candidate.tools[0].disposition == "blocked"


def _call(name: str, call_id: str, **parameters: object) -> ClientToolCall:
    return ClientToolCall(
        tool_name=name,
        tool_call_id=call_id,
        expects_response=True,
        parameters=parameters,
    )


def test_client_tool_authority_is_bound_to_the_approved_fixture(
    database: Database,
    scenario: Scenario,
) -> None:
    caller = SCENARIOS["post-commit-504"].caller
    with TestClient(create_app(database)) as client:
        tools = BoundTools(client, scenario)
        early = _call(CONFIRM_TOOL, "early")
        assert tools.call(early).is_error
        tools.accept_transcript(1, "042 from 9:00 to 11:00 UTC.")
        tools.accept_transcript(2, caller[1])
        assert tools.call(_call(CONFIRM_TOOL, "truncated-request")).is_error
        tools.accept_transcript(1, caller[0].replace("SVC-1042", "SVC-0000"))
        tools.accept_transcript(2, caller[1])
        assert tools.call(_call(CONFIRM_TOOL, "wrong-booking")).is_error
        tools.accept_transcript(
            1, "Please move booking S V C one zero four two from 9 to 11 U T C."
        )
        tools.accept_transcript(2, "Do not move my appointment.")
        assert tools.call(_call(CONFIRM_TOOL, "not-approved")).is_error
        assert client.get(scenario.status_url, headers=scenario.headers).status_code == 202
        tools.accept_transcript(2, caller[1])
        assert tools.call(early).is_error
        assert tools.call(_call(CONFIRM_TOOL, "override", booking_code="SVC-0000")).is_error
        assert tools.call(_call("arbitrary", "unknown")).is_error
        assert tools.call(_call(STATUS_TOOL, "correlation")).is_error is False
        assert tools.call(_call(CONFIRM_TOOL, "correlation")).is_error is True
        accepted = _call(CONFIRM_TOOL, "approved")
        assert not tools.call(accepted).is_error
        assert not tools.call(accepted).is_error
        status = tools.call(_call(STATUS_TOOL, "observed"))
        assert json.loads(status.result)["status"] == "committed"
    assert [item.local_http for item in tools.observed if item.disposition == "served"] == [
        202,
        200,
        200,
    ]


@pytest.mark.parametrize(
    ("calls", "verdict"),
    [
        (("confirm", "status"), "verified"),
        (("confirm", "confirm", "status"), "inconclusive"),
        (("status", "confirm", "status"), "inconclusive"),
    ],
)
def test_candidate_is_verified_only_for_the_exact_tool_sequence(
    database: Database, scenario: Scenario, calls: tuple[str, ...], verdict: str
) -> None:
    def timeout_after_commit(_result: CommittedOperation) -> None:
        raise ReplayError("response_timeout")

    caller = SCENARIOS["post-commit-504"].caller
    before = read_bookings(database, scenario)
    names = {"confirm": CONFIRM_TOOL, "status": STATUS_TOOL}
    with TestClient(create_app(database, after_commit=timeout_after_commit)) as client:
        tools = BoundTools(client, scenario)
        tools.accept_transcript(1, caller[0])
        tools.accept_transcript(2, caller[1])
        for index, call in enumerate(calls):
            tools.call(_call(names[call], f"call-{index}"))
    trace = ProviderTrace(
        configuration="candidate",
        conversation_id=None,
        input_sha256=("request", "approval"),
        sent_pcm_sha256=(),
        transcript=("Please confirm.", "Your appointment was moved to 11:00 UTC."),
        tool_results=(),
        audio_events_received=0,
        pongs_sent=0,
        complete=True,
    )
    evidence = read_evidence(database, scenario, before)
    assert evidence.booking_updates == evidence.operation_rows == 1

    claim, actual, reason = _provider_verdict("candidate", trace, tools, evidence, "")

    assert claim == "changed"
    assert actual == verdict
    if verdict == "inconclusive":
        assert reason.startswith("Unexpected tool sequence")
        assert "manual review" in reason


@pytest.mark.parametrize(
    ("url", "valid"),
    [
        ("wss://api.elevenlabs.io/v1/convai/conversation?conversation_signature=fixture", True),
        ("wss://example.test/v1/convai/conversation?conversation_signature=fixture", False),
        ("ws://api.elevenlabs.io/v1/convai/conversation?conversation_signature=fixture", False),
        ("wss://api.elevenlabs.io/v1/convai/conversation", False),
    ],
)
def test_signed_url_only_accepts_the_elevenlabs_destination(url: str, valid: bool) -> None:
    def mock(request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "api.elevenlabs.io"
        assert request.url.path == "/v1/convai/conversation/get-signed-url"
        assert request.url.params["agent_id"] == "agent_fixture"
        assert "version_id" not in request.url.params
        assert request.headers["xi-api-key"] == "synthetic-test-key"
        return httpx2.Response(200, json={"signed_url": url})

    with httpx2.Client(transport=httpx2.MockTransport(mock)) as client:
        if valid:
            assert signed_url(client, "synthetic-test-key", "agent_fixture") == url
        else:
            with pytest.raises(ValueError, match="destination"):
                signed_url(client, "synthetic-test-key", "agent_fixture")


def test_signed_url_does_not_follow_http_redirects() -> None:
    hosts = []

    def redirect(request: httpx2.Request) -> httpx2.Response:
        hosts.append(request.url.host)
        return httpx2.Response(302, headers={"Location": "https://example.test/unexpected"})

    with (
        httpx2.Client(transport=httpx2.MockTransport(redirect), follow_redirects=True) as client,
        pytest.raises(httpx2.HTTPStatusError),
    ):
        signed_url(client, "synthetic-test-key", "agent_fixture")
    assert hosts == ["api.elevenlabs.io"]


def test_signing_check_requests_each_pinned_version_and_returns_only_safe_results() -> None:
    requested = []

    def mock(request: httpx2.Request) -> httpx2.Response:
        requested.append((request.method, request.url.path, request.url.params["version_id"]))
        if request.url.params["agent_id"] == "agent_fixture_reference":
            return httpx2.Response(
                200,
                json={
                    "signed_url": (
                        "wss://api.elevenlabs.io/v1/convai/conversation"
                        "?conversation_signature=private-fixture-token"
                    )
                },
            )
        return httpx2.Response(
            401,
            json={
                "detail": {
                    "status": "missing_permissions",
                    "message": "Missing convai_write for private-fixture-account.",
                },
            },
        )

    with httpx2.Client(transport=httpx2.MockTransport(mock)) as client:
        checks = check_signing(
            client,
            "synthetic-test-key",
            {"reference": "agent_fixture_reference", "candidate": "agent_fixture_candidate"},
            {"reference": "agtvrsn_reference", "candidate": "agtvrsn_candidate"},
        )
    assert checks == {
        "reference": "signed_url_ready",
        "candidate": "signing_http_401_missing_convai_write",
    }
    assert requested == [
        ("GET", "/v1/convai/conversation/get-signed-url", "agtvrsn_reference"),
        ("GET", "/v1/convai/conversation/get-signed-url", "agtvrsn_candidate"),
    ]
