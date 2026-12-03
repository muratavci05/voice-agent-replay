CREATE TABLE runs (
    id uuid PRIMARY KEY,
    token_digest bytea NOT NULL CHECK (octet_length(token_digest) = 32),
    session_id uuid NOT NULL,
    proposal_version integer NOT NULL CHECK (proposal_version > 0),
    UNIQUE (id, session_id)
);

CREATE TABLE bookings (
    run_id uuid NOT NULL REFERENCES runs(id),
    code text NOT NULL,
    starts_at timestamptz NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    PRIMARY KEY (run_id, code)
);

-- A trusted caller provisions the approval. The agent can only redeem it.
CREATE TABLE proposals (
    run_id uuid NOT NULL,
    id uuid NOT NULL,
    session_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    booking_code text NOT NULL,
    booking_revision integer NOT NULL CHECK (booking_revision > 0),
    new_start_at timestamptz NOT NULL,
    approval_id uuid NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (run_id, id),
    UNIQUE (run_id, session_id, version),
    FOREIGN KEY (run_id, session_id) REFERENCES runs(id, session_id),
    FOREIGN KEY (run_id, booking_code) REFERENCES bookings(run_id, code)
);

CREATE TABLE operations (
    run_id uuid NOT NULL,
    id uuid NOT NULL,
    proposal_id uuid NOT NULL,
    request_digest bytea NOT NULL CHECK (octet_length(request_digest) = 32),
    booking_code text NOT NULL,
    previous_start_at timestamptz NOT NULL,
    new_start_at timestamptz NOT NULL,
    booking_revision integer NOT NULL CHECK (booking_revision > 1),
    PRIMARY KEY (run_id, id),
    UNIQUE (run_id, proposal_id),
    FOREIGN KEY (run_id, proposal_id) REFERENCES proposals(run_id, id),
    FOREIGN KEY (run_id, booking_code) REFERENCES bookings(run_id, code),
    CHECK (previous_start_at <> new_start_at)
);
