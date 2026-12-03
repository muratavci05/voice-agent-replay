from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from psycopg import Connection
from psycopg.rows import DictRow

from .contracts import BookingState, CommittedOperation, ConfirmRequest, ReplayError
from .database import Database

_FIND_OPERATION = """
    SELECT id AS operation_id, request_digest, booking_code, previous_start_at,
           new_start_at, booking_revision
      FROM operations WHERE run_id = %s AND id = %s
"""

_INSERT_OPERATION = """
    INSERT INTO operations (
        run_id, id, proposal_id, request_digest, booking_code,
        previous_start_at, new_start_at, booking_revision
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    RETURNING id AS operation_id, booking_code, previous_start_at, new_start_at, booking_revision
"""


@dataclass(frozen=True)
class Confirmation:
    operation: CommittedOperation
    replayed: bool


class BookingService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def confirm(
        self, run_id: UUID, token: str, proposal_id: UUID, request: ConfirmRequest
    ) -> Confirmation:
        digest = request.digest(proposal_id)
        with self.database.connect() as conn:
            # Serialize confirmations within a run. Other runs can progress independently.
            run = _authorize_run(conn, run_id, token, lock=True)
            existing = conn.execute(_FIND_OPERATION, (run_id, request.operation_id)).fetchone()
            if existing is not None:
                if existing["request_digest"] != digest:
                    raise ReplayError("idempotency_conflict")
                return Confirmation(CommittedOperation.model_validate(existing), replayed=True)

            proposal = _redeemable_proposal(conn, run_id, run, proposal_id, request)
            operation = _update_booking(conn, run_id, proposal_id, proposal, request, digest)
            # Exiting the connection context commits before the caller can see the result.
            return Confirmation(operation, replayed=False)

    def find_operation(
        self, run_id: UUID, token: str, operation_id: UUID
    ) -> CommittedOperation | None:
        with self.database.connect() as conn:
            _authorize_run(conn, run_id, token)
            row = conn.execute(_FIND_OPERATION, (run_id, operation_id)).fetchone()
            return CommittedOperation.model_validate(row) if row is not None else None

    def find_booking(self, run_id: UUID, token: str, code: str) -> BookingState:
        with self.database.connect() as conn:
            _authorize_run(conn, run_id, token)
            row = conn.execute(
                "SELECT code, starts_at, revision FROM bookings WHERE run_id = %s AND code = %s",
                (run_id, code),
            ).fetchone()
            if row is None:
                raise ReplayError("booking_not_found")
            return BookingState.model_validate(row)


def _authorize_run(
    conn: Connection[DictRow], run_id: UUID, token: str, *, lock: bool = False
) -> DictRow:
    query = "SELECT session_id, proposal_version FROM runs WHERE id = %s AND token_digest = %s"
    if lock:
        query += " FOR UPDATE"
    run = conn.execute(query, (run_id, sha256(token.encode()).digest())).fetchone()
    if run is None:
        raise ReplayError("run_not_found")
    return run


def _redeemable_proposal(
    conn: Connection[DictRow],
    run_id: UUID,
    run: DictRow,
    proposal_id: UUID,
    request: ConfirmRequest,
) -> DictRow:
    proposal = conn.execute(
        """
        SELECT version, booking_code, booking_revision, new_start_at,
               expires_at > clock_timestamp() AS valid,
               EXISTS (
                   SELECT 1 FROM operations
                   WHERE run_id = proposals.run_id AND proposal_id = proposals.id
               ) AS consumed
        FROM proposals
        WHERE run_id = %s AND id = %s AND session_id = %s AND approval_id = %s
        """,
        (run_id, proposal_id, run["session_id"], request.approval_id),
    ).fetchone()
    if proposal is None or proposal["new_start_at"] != request.new_start_at:
        raise ReplayError("approval_invalid")
    if proposal["consumed"]:
        raise ReplayError("approval_consumed")
    if not proposal["valid"] or proposal["version"] != run["proposal_version"]:
        raise ReplayError("proposal_stale")
    return proposal


def _update_booking(
    conn: Connection[DictRow],
    run_id: UUID,
    proposal_id: UUID,
    proposal: DictRow,
    request: ConfirmRequest,
    digest: bytes,
) -> CommittedOperation:
    code = proposal["booking_code"]
    booking = conn.execute(
        """
        SELECT starts_at, revision FROM bookings
        WHERE run_id = %s AND code = %s AND revision = %s AND starts_at <> %s
        FOR NO KEY UPDATE
        """,
        (run_id, code, proposal["booking_revision"], request.new_start_at),
    ).fetchone()
    if booking is None:
        raise ReplayError("booking_changed")

    revision = booking["revision"] + 1
    conn.execute(
        "UPDATE bookings SET starts_at = %s, revision = %s WHERE run_id = %s AND code = %s",
        (request.new_start_at, revision, run_id, code),
    )
    operation = conn.execute(
        _INSERT_OPERATION,
        (
            run_id,
            request.operation_id,
            proposal_id,
            digest,
            code,
            booking["starts_at"],
            request.new_start_at,
            revision,
        ),
    ).fetchone()
    return CommittedOperation.model_validate(operation)
