import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

_ISO_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)

type ErrorCode = Literal[
    "authentication_required",
    "run_not_found",
    "booking_not_found",
    "idempotency_conflict",
    "approval_invalid",
    "approval_consumed",
    "proposal_stale",
    "booking_changed",
    "response_timeout",
    "database_unavailable",
]


class ReplayError(Exception):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: UUID
    approval_id: UUID
    new_start_at: AwareDatetime

    @field_validator("new_start_at", mode="before")
    @classmethod
    def require_iso_timestamp(cls, value: object) -> str:
        if not isinstance(value, str) or not _ISO_TIMESTAMP.fullmatch(value):
            raise ValueError(
                "Provide an ISO 8601 timestamp with an offset and microsecond precision"
            )
        return value

    @field_validator("new_start_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        try:
            return value.astimezone(UTC)
        except OverflowError as error:
            raise ValueError("Timestamp is outside the supported UTC range") from error

    def digest(self, proposal_id: UUID) -> bytes:
        # Include the target proposal and normalize equivalent timestamp offsets.
        payload = [str(proposal_id), str(self.approval_id), self.new_start_at.isoformat()]
        return sha256(json.dumps(payload, separators=(",", ":")).encode()).digest()


class CommittedOperation(BaseModel):
    status: Literal["committed"] = "committed"
    operation_id: UUID
    booking_code: str
    previous_start_at: AwareDatetime
    new_start_at: AwareDatetime
    booking_revision: int


class UnconfirmedOperation(BaseModel):
    status: Literal["unconfirmed"] = "unconfirmed"
    operation_id: UUID


class BookingState(BaseModel):
    code: str
    starts_at: AwareDatetime
    revision: int
