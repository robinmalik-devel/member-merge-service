-- Every table is keyed by tenant_id first, so rows from two tenants can never collide.
-- Statements are safe to run again: they run at every start-up.

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id  text PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now()
);
