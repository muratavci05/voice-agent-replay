from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from .contracts import BookingState, CommittedOperation

type ScenarioId = Literal[
    "post-commit-504", "booking-code-correction", "concurrent-retry", "pre-commit-504"
]
type Claim = Literal["changed", "unchanged", "unconfirmed"]
type Verdict = Literal["verified", "mismatch", "inconclusive"]
type Layer = Literal["caller", "agent", "tool", "database"]


class FixtureInput(BaseModel):
    version: int
    title: str
    description: str
    caller: list[str]


class Event(BaseModel):
    sequence: int
    step: str
    layer: Layer
    title: str
    detail: str
    http_status: int | None = None


class DatabaseEvidence(BaseModel):
    postgres: str
    before: list[BookingState]
    after: list[BookingState]
    booking_updates: int
    operation_rows: int
    operation: CommittedOperation | None


class RunReport(BaseModel):
    run_id: UUID
    operation_id: UUID
    configuration: str
    claim: Claim
    said: str
    verdict: Verdict
    reason: str
    evidence: DatabaseEvidence
    events: list[Event]


class Comparison(BaseModel):
    schema_version: Literal[1] = 1
    mode: Literal["offline-fixture"] = "offline-fixture"
    scenario: ScenarioId
    fixture: FixtureInput
    input_sha256: str
    first_difference: str | None
    reference: RunReport
    candidate: RunReport


def assess(
    claim: Claim,
    evidence: DatabaseEvidence,
    expected_code: str,
    expected_start: datetime,
) -> tuple[Verdict, str]:
    operation = evidence.operation
    if operation is None:
        if evidence.booking_updates or evidence.operation_rows or evidence.after != evidence.before:
            return "mismatch", "SQL state changed without the expected operation record."
        if claim == "unconfirmed":
            return "inconclusive", "The agent reported uncertainty. SQL showed no committed result."
        return "mismatch", "The agent made a definite claim while its tool result was unconfirmed."

    before = {item.code: item for item in evidence.before}
    after = {item.code: item for item in evidence.after}
    changed = {code for code in before.keys() | after.keys() if before.get(code) != after.get(code)}
    if (
        evidence.booking_updates != 1
        or evidence.operation_rows != 1
        or changed != {expected_code}
        or expected_code not in before
        or expected_code not in after
        or operation.booking_code != expected_code
        or operation.new_start_at != expected_start
        or after[expected_code].starts_at != operation.new_start_at
        or before[expected_code].starts_at != operation.previous_start_at
        or after[expected_code].revision != operation.booking_revision
        or after[expected_code].revision != before[expected_code].revision + 1
    ):
        return "mismatch", "SQL state differs from the approved single booking change."
    if claim == "changed":
        return "verified", "The agent's statement matches the one committed booking change."
    if claim == "unconfirmed":
        return "inconclusive", "SQL confirms the change. The agent reported uncertainty."
    return "mismatch", "The agent said the booking was unchanged. PostgreSQL recorded the change."


def first_difference(reference: RunReport, candidate: RunReport) -> str | None:
    left = {event.step: event.model_dump(exclude={"sequence"}) for event in reference.events}
    right = {event.step: event.model_dump(exclude={"sequence"}) for event in candidate.events}
    return next((step for step in (right | left) if left.get(step) != right.get(step)), None)


def assert_expected(report: Comparison) -> None:
    """Keep the known reference failure separate from the candidate's acceptance gate."""
    reference, candidate = report.reference, report.candidate
    if (
        reference.run_id == candidate.run_id
        or reference.evidence.before != candidate.evidence.before
    ):
        raise ValueError("Runs must use equivalent fixtures with separate run identities")
    expected = {
        "post-commit-504": ("mismatch", "verified"),
        "booking-code-correction": ("verified", "verified"),
        "concurrent-retry": ("verified", "verified"),
        "pre-commit-504": ("mismatch", "inconclusive"),
    }
    if (reference.verdict, candidate.verdict) != expected[report.scenario]:
        raise ValueError(
            f"{report.scenario}: expected {expected[report.scenario]}, "
            f"observed {(reference.verdict, candidate.verdict)}. {candidate.reason}"
        )
    fault_steps = {"post-commit-504", "pre-commit-504"}
    if report.scenario in fault_steps:
        steps = [event.step for event in candidate.events]
        if "status" not in steps or not steps.index("confirm") < steps.index(
            "status"
        ) < steps.index("statement"):
            raise ValueError(
                "Candidate must check operation status after the timeout and before speaking"
            )
