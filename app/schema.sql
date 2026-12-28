-- Every table is keyed by tenant_id first, so rows from two tenants can never collide.
-- Statements are safe to run again: they run at every start-up.

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id  text PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- One row per ingest request. Holds counts only, never member data.
CREATE TABLE IF NOT EXISTS ingest_runs (
    tenant_id     text NOT NULL REFERENCES tenants,
    run_id        uuid NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('members', 'claims')),
    file_sha256   text NOT NULL,
    snapshot_date date,
    page          int,
    total_pages   int,
    received      int NOT NULL,
    new_versions  int NOT NULL,
    replayed      int NOT NULL,
    dead_lettered int NOT NULL,
    started_at    timestamptz NOT NULL,
    finished_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id)
);

-- Every distinct version of every source record, exactly as received. Nothing is updated
-- in place, so replays add nothing and arrival order does not matter.
CREATE TABLE IF NOT EXISTS member_versions (
    tenant_id     text NOT NULL REFERENCES tenants,
    member_id     text NOT NULL,
    content_hash  text NOT NULL,
    payload       jsonb NOT NULL,
    snapshot_date date NOT NULL,  -- newest export that contained this version
    first_run_id  uuid NOT NULL,
    PRIMARY KEY (tenant_id, member_id, content_hash)
);

CREATE TABLE IF NOT EXISTS claims (
    tenant_id     text NOT NULL REFERENCES tenants,
    member_id     text NOT NULL,
    code          text NOT NULL,
    service_date  date NOT NULL,
    received_date date NOT NULL,
    note          text NOT NULL,
    PRIMARY KEY (tenant_id, member_id, code, service_date)
);

-- Records that could not be used, kept so they can be fixed and sent again.
CREATE TABLE IF NOT EXISTS dead_letters (
    tenant_id    text NOT NULL REFERENCES tenants,
    kind         text NOT NULL,
    payload_hash text NOT NULL,
    reason       text NOT NULL,
    payload      jsonb NOT NULL,
    first_run_id uuid NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, kind, payload_hash)
);

-- One row per real person. Always recalculated from member_versions, never edited by hand.
CREATE TABLE IF NOT EXISTS golden_members (
    tenant_id            text NOT NULL REFERENCES tenants,
    golden_id            uuid NOT NULL,
    first_name           text NOT NULL,
    last_name            text NOT NULL,
    birth_year           int NOT NULL,
    sex                  text,
    preferred_language   text,
    phone                text,
    care_manager         text,
    risk_score           double precision,
    open_gaps            text[] NOT NULL,
    last_contact_at      timestamptz,
    last_contact_outcome text,
    opted_out            boolean NOT NULL,
    enrollment_status    text NOT NULL,
    member_ids           text[] NOT NULL,
    flags                text[] NOT NULL,
    possible_duplicates  uuid[] NOT NULL,
    sources              jsonb NOT NULL,  -- which source record each value came from
    updated_at           timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, golden_id)
);
CREATE INDEX IF NOT EXISTS golden_by_care_manager ON golden_members (tenant_id, care_manager);

-- Which person each source record belongs to.
CREATE TABLE IF NOT EXISTS member_links (
    tenant_id text NOT NULL,
    member_id text NOT NULL,
    golden_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, member_id),
    FOREIGN KEY (tenant_id, golden_id) REFERENCES golden_members ON DELETE CASCADE
);

-- Audit trail: when source records were joined into one person, or separated again.
CREATE TABLE IF NOT EXISTS merge_events (
    event_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id  text NOT NULL REFERENCES tenants,
    action     text NOT NULL CHECK (action IN ('merged', 'separated')),
    member_ids text[] NOT NULL,
    rule       text NOT NULL,
    run_id     uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
