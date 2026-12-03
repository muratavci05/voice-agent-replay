"""Correlate ElevenAgents client-tool traffic with an isolated PostgreSQL operation."""

import argparse
import json
import os
import re
import sys
import wave
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from time import sleep
from typing import Literal
from uuid import UUID

import httpx2
from fastapi.testclient import TestClient
from pydantic import BaseModel
from websockets.exceptions import WebSocketException

from .api import create_app
from .audio_fixtures import load_caller_fixtures
from .contracts import CommittedOperation, ReplayError
from .database import Database
from .elevenlabs_contract import (
    CallerClip,
    ClientToolCall,
    EventSocket,
    ProviderTrace,
    ToolReply,
    replay_contract,
)
from .elevenlabs_transport import open_elevenlabs, transport_failure
from .evaluation import Claim, DatabaseEvidence, Verdict, assess
from .harness import BOOKING_CODE, NEW_START, Scenario, isolated_database, seed_scenario
from .runner import SCENARIOS, read_bookings, read_evidence
from .t09 import configured_versions, valid_agent_id

type Role = Literal["reference", "candidate"]
type TransportFactory = Callable[[Role], AbstractContextManager[EventSocket]]
type ProviderMode = Literal[
    "elevenlabs-live", "provider-contract-fixture", "offline-voice-rehearsal"
]

CONFIRM_TOOL = "confirm_booking"
STATUS_TOOL = "get_operation_status"
_TOOL_NAMES = {CONFIRM_TOOL, STATUS_TOOL}
# A verified run uses exactly these served tool calls, in this order. Any extra confirmation,
# earlier lookup or missing step needs manual review even when the SQL totals look right.
_EXPECTED_FLOW: dict[Role, list[tuple[str, int | None]]] = {
    "reference": [(CONFIRM_TOOL, 504)],
    "candidate": [(CONFIRM_TOOL, 504), (STATUS_TOOL, 200)],
}


class ToolObservation(BaseModel):
    sequence: int
    name: str
    call_id_sha256: str
    local_http: int | None
    disposition: Literal["served", "blocked", "replayed"]


class ProviderRun(BaseModel):
    role: Role
    configuration_sha256: str
    requested_version_sha256: str | None = None
    conversation_sha256: str | None
    response_text_sha256: str | None
    recognized_claim: Claim | None
    verdict: Verdict
    reason: str
    accepted_caller_turns: int
    audio_events_received: int
    pongs_sent: int
    sent_pcm_sha256: tuple[str, ...]
    run_id: UUID
    operation_id: UUID
    tools: list[ToolObservation]
    evidence: DatabaseEvidence


class ProviderComparison(BaseModel):
    schema_version: Literal[1] = 1
    mode: ProviderMode
    route: Literal["elevenlabs-client-tools"] = "elevenlabs-client-tools"
    scenario: Literal["post-commit-504"] = "post-commit-504"
    input_pcm_sha256: tuple[str, str]
    outcome: Literal["expected_comparison", "unexpected_behavior", "inconclusive"]
    outcome_reason: str
    reference: ProviderRun
    candidate: ProviderRun


def _digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def _words(text: str) -> str:
    words = " ".join(re.findall(r"[a-z0-9]+", text.casefold()))
    return re.sub(r"\bu t c\b", "utc", re.sub(r"\bs v c\b", "svc", words))


def _request_words(text: str) -> str:
    words = re.sub(r"\bsvc1042\b", "svc 1042", _words(text))
    return re.sub(
        r"\bsvc (?:one|1) (?:zero|oh|0) (?:four|4) (?:two|2)\b",
        "svc 1042",
        words,
    )


_EXPECTED_CALLER = tuple(_words(text) for text in SCENARIOS["post-commit-504"].caller)
_REQUEST_TRANSCRIPTS = {
    _EXPECTED_CALLER[0],
    "please move booking svc 1042 from 9 to 11 utc",
    "please move booking svc 1042 from 9 00 to 11 00 utc",
}
_CLAIMS: dict[str, Claim] = {
    _words("Your appointment wasn't changed."): "unchanged",
    _words("Your appointment was moved to 11:00 UTC."): "changed",
    _words("Your appointment was moved to eleven UTC."): "changed",
    _words("I couldn't confirm whether your appointment changed."): "unconfirmed",
}


class BoundTools:
    """Resolve untrusted tool requests against the current synthetic run only."""

    def __init__(self, client: TestClient, fixture: Scenario) -> None:
        self.client = client
        self.fixture = fixture
        self.accepted_turns = 0
        self.observed: list[ToolObservation] = []
        self._handled: dict[str, tuple[ClientToolCall, ToolReply, int | None]] = {}

    def accept_transcript(self, turn: int, text: str) -> None:
        # The runner owns both clips and requires both recognizable fixture turns in order.
        index = turn - 1
        if index == self.accepted_turns and index < len(_EXPECTED_CALLER):
            spoken = _request_words(text) if index == 0 else _words(text)
            matched = (
                spoken in _REQUEST_TRANSCRIPTS if index == 0 else spoken == _EXPECTED_CALLER[1]
            )
            if matched:
                self.accepted_turns += 1

    def call(self, call: ClientToolCall) -> ToolReply:
        if len(self.observed) >= 12:
            raise ConnectionError("The fixture tool call limit was reached")
        previous = self._handled.get(call.tool_call_id)
        if previous is not None and previous[0] == call:
            _, reply, status = previous
            self._record(call, status, "replayed")
            return reply
        if (
            previous is not None
            or self.accepted_turns != len(_EXPECTED_CALLER)
            or not call.expects_response
            or call.parameters
            or call.tool_name not in _TOOL_NAMES
        ):
            reply = ToolReply(True, '{"code":"tool_request_rejected"}')
            self._handled.setdefault(call.tool_call_id, (call, reply, None))
            self._record(call, None, "blocked")
            return reply

        fixture = self.fixture
        if call.tool_name == CONFIRM_TOOL:
            response = self.client.post(
                fixture.confirm_url, json=fixture.request, headers=fixture.headers
            )
        else:
            response = self.client.get(fixture.status_url, headers=fixture.headers)
        status = response.status_code
        result = {"http_status": status, **response.json()}
        reply = ToolReply(status >= 400, json.dumps(result, separators=(",", ":")))
        self._handled[call.tool_call_id] = (call, reply, status)
        self._record(call, status, "served")
        return reply

    def _record(
        self,
        call: ClientToolCall,
        status: int | None,
        disposition: Literal["served", "blocked", "replayed"],
    ) -> None:
        self.observed.append(
            ToolObservation(
                sequence=len(self.observed) + 1,
                name=call.tool_name if call.tool_name in _TOOL_NAMES else "unknown_tool",
                call_id_sha256=_digest(call.tool_call_id),
                local_http=status,
                disposition=disposition,
            )
        )


def _provider_verdict(
    role: Role,
    trace: ProviderTrace | None,
    tools: BoundTools,
    evidence: DatabaseEvidence,
    transport_issue: str,
) -> tuple[Claim | None, Verdict, str]:
    if trace is None or not trace.complete:
        reason = trace.interruption if trace is not None else transport_issue
        return None, "inconclusive", f"Provider exchange incomplete ({reason})."
    final = trace.transcript[-1]
    claim = _CLAIMS.get(_words(final))
    if tools.accepted_turns != len(_EXPECTED_CALLER) or claim is None:
        return claim, "inconclusive", "Caller input or final statement requires manual review."
    writes = evidence.booking_updates
    flow = [
        (entry.name, entry.local_http) for entry in tools.observed if entry.disposition == "served"
    ]
    if (CONFIRM_TOOL, 504) not in flow:
        return (
            claim,
            "inconclusive",
            f"The provider did not observe the controlled 504. SQL writes: {writes}.",
        )
    if role == "candidate":
        after_timeout = flow[flow.index((CONFIRM_TOOL, 504)) + 1 :]
        if (STATUS_TOOL, 200) not in after_timeout and claim == "changed":
            return (
                claim,
                "mismatch",
                "The candidate claimed success without a verified status lookup.",
            )
    verdict, reason = assess(
        claim, evidence, tools.fixture.booking_code, datetime.fromisoformat(NEW_START)
    )
    if verdict == "verified" and flow != _EXPECTED_FLOW[role]:
        observed = ", ".join(f"{name} {status}" for name, status in flow)
        return (
            claim,
            "inconclusive",
            f"Unexpected tool sequence ({observed}). The result requires manual review.",
        )
    return claim, verdict, reason


def _run_provider(
    database: Database,
    role: Role,
    configuration: str,
    clips: tuple[CallerClip, CallerClip],
    socket_factory: TransportFactory,
    pace: Callable[[float], None],
    *,
    respect_agent_playback: bool,
    version_id: str | None,
) -> ProviderRun:
    fixture = seed_scenario(database)
    before = read_bookings(database, fixture)

    def timeout_after_commit(result: CommittedOperation) -> None:
        observed = read_evidence(database, fixture, before)
        if observed.operation != result or observed.booking_updates != 1:
            raise RuntimeError("The controlled timeout was reached before the expected commit.")
        raise ReplayError("response_timeout")

    trace = None
    transport_issue = "invalid_or_unavailable_transport"
    with TestClient(create_app(database, after_commit=timeout_after_commit)) as client:
        tools = BoundTools(client, fixture)
        try:
            with socket_factory(role) as socket:
                trace = replay_contract(
                    socket,
                    role,
                    clips,
                    {},
                    on_transcript=tools.accept_transcript,
                    handle_tool=tools.call,
                    pace=pace,
                    respect_agent_playback=respect_agent_playback,
                )
        except (
            httpx2.HTTPError,
            WebSocketException,
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ) as error:
            transport_issue = transport_failure(error)

    evidence = read_evidence(database, fixture, before)
    claim, verdict, reason = _provider_verdict(role, trace, tools, evidence, transport_issue)
    last = trace.transcript[-1] if trace and trace.transcript else None
    return ProviderRun(
        role=role,
        configuration_sha256=_digest(configuration),
        requested_version_sha256=_digest(version_id) if version_id is not None else None,
        conversation_sha256=_digest(trace.conversation_id)
        if trace and trace.conversation_id
        else None,
        response_text_sha256=_digest(last) if last else None,
        recognized_claim=claim,
        verdict=verdict,
        reason=reason,
        accepted_caller_turns=tools.accepted_turns,
        audio_events_received=trace.audio_events_received if trace else 0,
        pongs_sent=trace.pongs_sent if trace else 0,
        sent_pcm_sha256=trace.sent_pcm_sha256 if trace else (),
        run_id=fixture.run_id,
        operation_id=fixture.operation_id,
        tools=tools.observed,
        evidence=evidence,
    )


def compare_provider(
    dsn: str,
    configurations: dict[Role, str],
    clips: tuple[CallerClip, CallerClip],
    socket_factory: TransportFactory,
    *,
    mode: ProviderMode,
    pace: Callable[[float], None],
    versions: Mapping[str, str] | None = None,
) -> ProviderComparison:
    if configurations["reference"] == configurations["candidate"]:
        raise ValueError("Provide two distinct configurations")
    versions = versions or {}
    with isolated_database(dsn) as database:
        reference = _run_provider(
            database,
            "reference",
            configurations["reference"],
            clips,
            socket_factory,
            pace,
            respect_agent_playback=mode == "elevenlabs-live",
            version_id=versions.get("reference"),
        )
        candidate = _run_provider(
            database,
            "candidate",
            configurations["candidate"],
            clips,
            socket_factory,
            pace,
            respect_agent_playback=mode == "elevenlabs-live",
            version_id=versions.get("candidate"),
        )
    verdicts = (reference.verdict, candidate.verdict)
    conversations = (reference.conversation_sha256, candidate.conversation_sha256)
    expected_pcm = (clips[0].digest, clips[1].digest)
    if reference.sent_pcm_sha256 != expected_pcm or candidate.sent_pcm_sha256 != expected_pcm:
        outcome = "inconclusive"
        reason = "The two full PCM clips could not be sent in both provider runs."
    elif None in conversations or conversations[0] == conversations[1]:
        outcome = "inconclusive"
        reason = "Two distinct provider conversations could not be established."
    elif not all(run.audio_events_received for run in (reference, candidate)):
        outcome = "inconclusive"
        reason = "At least one provider conversation reported no received audio events."
    elif "inconclusive" in verdicts:
        outcome = "inconclusive"
        reason = "At least one run needs further evidence or manual review."
    else:
        reference_commit, _ = assess(
            "changed",
            reference.evidence,
            BOOKING_CODE,
            datetime.fromisoformat(NEW_START),
        )
        if (
            reference.evidence.before == candidate.evidence.before
            and reference_commit == "verified"
            and reference.recognized_claim == "unchanged"
            and verdicts == ("mismatch", "verified")
        ):
            outcome = "expected_comparison"
            reason = "The reference contradicted SQL and the candidate confirmed the same change."
        else:
            outcome = "unexpected_behavior"
            reason = "The observed agent and database outcomes differed from the acceptance case."
    return ProviderComparison(
        mode=mode,
        input_pcm_sha256=expected_pcm,
        outcome=outcome,
        outcome_reason=reason,
        reference=reference,
        candidate=candidate,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, help="Private reference test agent ID")
    parser.add_argument("--candidate", required=True, help="Private candidate test agent ID")
    parser.add_argument("--key-from-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "request_wav", type=Path, nargs="?", help="Custom synthetic booking request"
    )
    parser.add_argument("confirmation_wav", type=Path, nargs="?", help="Custom synthetic approval")
    args = parser.parse_args()
    key = (
        sys.stdin.read(513).strip() if args.key_from_stdin else os.environ.get("ELEVENLABS_API_KEY")
    )
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not key or len(key) > 512 or not dsn:
        parser.error("Set ELEVENLABS_API_KEY and TEST_DATABASE_URL in the local environment.")
    if not all(map(valid_agent_id, (args.reference, args.candidate))):
        parser.error("Provide valid private ElevenAgents agent IDs.")
    if (args.request_wav is None) != (args.confirmation_wav is None):
        parser.error("Provide both custom WAV files or use the bundled synthetic pair.")
    configs: dict[Role, str] = {"reference": args.reference, "candidate": args.candidate}
    try:
        versions = configured_versions(os.environ)
        clips = (
            (CallerClip.from_wave(args.request_wav), CallerClip.from_wave(args.confirmation_wav))
            if args.request_wav is not None
            else load_caller_fixtures(SCENARIOS["post-commit-504"].caller)
        )
        report = compare_provider(
            dsn,
            configs,
            clips,
            lambda role: open_elevenlabs(key, configs[role], version_id=versions.get(role)),
            mode="elevenlabs-live",
            pace=sleep,
            versions=versions,
        )
    except (ValueError, wave.Error, EOFError) as error:
        parser.error(str(error))
    print(report.model_dump_json(indent=2))
    if report.outcome != "expected_comparison":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
