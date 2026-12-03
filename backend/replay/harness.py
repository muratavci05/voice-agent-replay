"""Disposable PostgreSQL schemas and trusted synthetic approvals for local replays."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID, uuid4

from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow

from .database import Database

ORIGINAL_START = "2035-09-18T09:00:00Z"
NEW_START = "2035-09-18T11:00:00Z"
BOOKING_CODE = "SVC-1042"
CORRECTED_CODE = "SVC-1088"
CORRECTED_START = "2035-09-18T10:00:00Z"
_SCHEMA = Path(__file__).with_name("schema.sql")

_AUDIT = """
CREATE TABLE observed_booking_writes (run_id uuid NOT NULL, booking_code text NOT NULL);

CREATE FUNCTION observe_booking_write() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO observed_booking_writes VALUES (NEW.run_id, NEW.code);
    RETURN NEW;
END;
$$;

CREATE TRIGGER observe_booking_write AFTER UPDATE ON bookings
FOR EACH ROW EXECUTE FUNCTION observe_booking_write();
"""


@contextmanager
def isolated_database(dsn: str) -> Iterator[Database]:
    namespace = f"replay_{uuid4().hex}"
    schema = sql.Identifier(namespace)
    test_db = Database(
        make_conninfo(
            dsn,
            application_name=namespace,
            options=(
                f"-csearch_path={namespace},pg_catalog -ctimezone=UTC -cstatement_timeout=10000"
            ),
        )
    )
    with test_db.connect() as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        conn.execute(_SCHEMA.read_text(encoding="utf-8"))
        conn.execute(_AUDIT)
    try:
        yield test_db
    finally:
        with test_db.connect() as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


@dataclass(frozen=True)
class Scenario:
    run_id: UUID
    proposal_id: UUID
    operation_id: UUID
    approval_id: UUID
    token: str = field(repr=False)
    booking_code: str = BOOKING_CODE

    @property
    def confirm_url(self) -> str:
        return f"/runs/{self.run_id}/proposals/{self.proposal_id}/confirm"

    @property
    def status_url(self) -> str:
        return f"/runs/{self.run_id}/operations/{self.operation_id}"

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    @property
    def request(self) -> dict[str, str]:
        return {
            "operation_id": str(self.operation_id),
            "approval_id": str(self.approval_id),
            "new_start_at": NEW_START,
        }

    def booking_url(self, code: str) -> str:
        return f"/runs/{self.run_id}/bookings/{code}"


def seed_scenario(database: Database, *, include_correction: bool = False) -> Scenario:
    fixture = Scenario(uuid4(), uuid4(), uuid4(), uuid4(), token_urlsafe(32))
    with database.connect() as conn:
        conn.execute(
            """
            INSERT INTO runs (id, token_digest, session_id, proposal_version)
            VALUES (%s, %s, %s, 1)
            """,
            (fixture.run_id, sha256(fixture.token.encode()).digest(), uuid4()),
        )
        conn.execute(
            "INSERT INTO bookings (run_id, code, starts_at, revision) VALUES (%s, %s, %s, 1)",
            (fixture.run_id, BOOKING_CODE, ORIGINAL_START),
        )
        if include_correction:
            conn.execute(
                "INSERT INTO bookings (run_id, code, starts_at, revision) VALUES (%s, %s, %s, 1)",
                (fixture.run_id, CORRECTED_CODE, CORRECTED_START),
            )
        _insert_proposal(conn, fixture, 1)
    return fixture


def approve_selection(
    database: Database, fixture: Scenario, *, booking_code: str, sequence: int
) -> Scenario | None:
    """Provision only newer user selections, even if an old lookup returns later."""
    updated = Scenario(fixture.run_id, uuid4(), uuid4(), uuid4(), fixture.token, booking_code)
    with database.connect() as conn:
        advanced = conn.execute(
            """
            UPDATE runs SET proposal_version = %s
            WHERE id = %s AND proposal_version < %s
            """,
            (sequence, fixture.run_id, sequence),
        )
        if advanced.rowcount == 0:
            return None
        _insert_proposal(conn, updated, sequence)
    return updated


def _insert_proposal(conn: Connection[DictRow], fixture: Scenario, version: int) -> None:
    inserted = conn.execute(
        """
        INSERT INTO proposals (
            run_id, id, session_id, version, booking_code, booking_revision,
            new_start_at, approval_id, expires_at
        )
        SELECT runs.id, %s, runs.session_id, %s, bookings.code, bookings.revision,
               %s, %s, clock_timestamp() + interval '10 minutes'
        FROM runs JOIN bookings ON bookings.run_id = runs.id
        WHERE runs.id = %s AND bookings.code = %s
        """,
        (
            fixture.proposal_id,
            version,
            NEW_START,
            fixture.approval_id,
            fixture.run_id,
            fixture.booking_code,
        ),
    )
    if inserted.rowcount != 1:
        raise LookupError(f"Unknown synthetic booking {fixture.booking_code}")
