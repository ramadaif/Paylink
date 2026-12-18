-- Member 2 (020): Billers and Reconciliation
-- Plain SQL migration (applied in name order by the project migration runner).
-- Covers: biller catalog/admin, payments, callback logs, reconciliation.

BEGIN;

CREATE TABLE IF NOT EXISTS billers (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    protocol        TEXT NOT NULL DEFAULT 'REST_JSON',
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS biller_services (
    id              SERIAL PRIMARY KEY,
    biller_id       INTEGER NOT NULL REFERENCES billers(id) ON DELETE CASCADE,
    service_type    TEXT NOT NULL,
    required_fields JSONB NOT NULL DEFAULT '[]'::jsonb,
    min_amount      NUMERIC(12,2) NOT NULL CHECK (min_amount > 0),
    max_amount      NUMERIC(12,2) NOT NULL CHECK (max_amount > 0),
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT biller_services_amount_range CHECK (max_amount >= min_amount)
);

CREATE TABLE IF NOT EXISTS payments (
    reference              TEXT PRIMARY KEY,
    biller_name            TEXT NOT NULL,
    account_ref            TEXT NOT NULL,
    bill_amount            NUMERIC(12,2) NOT NULL CHECK (bill_amount > 0),
    fee_amount             NUMERIC(12,2) NOT NULL DEFAULT 0.00 CHECK (fee_amount >= 0),
    total_amount           NUMERIC(12,2) NOT NULL CHECK (total_amount >= 0),
    status                 TEXT NOT NULL, -- INITIATED, FUNDS_HELD, SENT_TO_BILLER, COMPLETED, FAILED, UNKNOWN, REFUNDED
    held                   BOOLEAN NOT NULL DEFAULT FALSE,
    failure_reason         TEXT NULL,
    provider_reference     TEXT NULL,
    history                JSONB NOT NULL DEFAULT '[]'::jsonb,
    retry_schedule_seconds JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at             DATE NOT NULL DEFAULT CURRENT_DATE
);

CREATE INDEX IF NOT EXISTS idx_payments_status ON payments(status);
CREATE INDEX IF NOT EXISTS idx_payments_biller_name ON payments(biller_name);
CREATE INDEX IF NOT EXISTS idx_payments_created_at ON payments(created_at);

CREATE TABLE IF NOT EXISTS callback_logs (
    id          SERIAL PRIMARY KEY,
    reference   TEXT NOT NULL,
    outcome     TEXT NOT NULL,
    status      TEXT NOT NULL, -- APPLIED, DUPLICATE_IGNORED, INVALID_OUTCOME, UNKNOWN_REFERENCE
    note        TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_callback_logs_reference ON callback_logs(reference);

CREATE TABLE IF NOT EXISTS reconciliation_runs (
    id                       SERIAL PRIMARY KEY,
    biller_name              TEXT NOT NULL,
    business_date            DATE NOT NULL,
    matched_count            INTEGER NOT NULL DEFAULT 0,
    total_settlement_records INTEGER NOT NULL DEFAULT 0,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reconciliation_differences (
    id                SERIAL PRIMARY KEY,
    run_id            INTEGER NOT NULL REFERENCES reconciliation_runs(id) ON DELETE CASCADE,
    reference         TEXT NOT NULL,
    kind              TEXT NOT NULL, -- e.g. BILLER_PAID_BUT_PAYLINK_FAILED, STATUS_MISMATCH
    details           TEXT NOT NULL DEFAULT '',
    paylink_status    TEXT NULL,
    settlement_status TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_recon_differences_run_id ON reconciliation_differences(run_id);

COMMIT;
