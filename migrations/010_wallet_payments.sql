-- Member 1 (010): ERD-aligned Accounts, Wallet, Ledger, Payment flow, Audit and Config.
-- Source: docs/design/er-diagram.puml
-- Money is NUMERIC(14,2), never float. There is NO balance column on wallet;
-- balances are the sum of ledger_entry.available_delta / held_delta.
--
-- Boundary with 020: Member 2 owns billers, biller_services, payments,
-- callback_logs and reconciliation_*. This migration therefore uses
-- "wallet_payment" (not "payment" / "payments") for Member 1's orchestration
-- record, and stores biller_service_id as a plain INTEGER because the
-- referenced table is created later by 020.

BEGIN;

-- ---------- Accounts and wallet ----------
CREATE TABLE IF NOT EXISTS app_user (
    id                  BIGSERIAL PRIMARY KEY,
    name                TEXT NOT NULL,
    phone               TEXT NOT NULL UNIQUE,
    password_hash       TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    role                TEXT NOT NULL DEFAULT 'CUSTOMER'
                        CHECK (role IN ('CUSTOMER', 'AGENT', 'ADMIN', 'SUPPORT')),
    verification_level  TEXT NOT NULL DEFAULT 'BASIC'
                        CHECK (verification_level IN ('BASIC', 'VERIFIED')),
    status              TEXT NOT NULL DEFAULT 'ACTIVE'
                        CHECK (status IN ('ACTIVE', 'BLOCKED'))
);

CREATE TABLE IF NOT EXISTS wallet (
    id          BIGSERIAL PRIMARY KEY,
    type        TEXT NOT NULL,
    owner_id    BIGINT NULL REFERENCES app_user(id), -- NULL for system wallets
    currency    CHAR(3) NOT NULL DEFAULT 'EGP',
    version     BIGINT NOT NULL DEFAULT 0            -- optimistic lock, not a balance
);

CREATE INDEX IF NOT EXISTS idx_wallet_owner ON wallet(owner_id);

-- ---------- Member 1 payment record (kept distinct from 020.payments) ----------
CREATE TABLE IF NOT EXISTS wallet_payment (
    id                BIGSERIAL PRIMARY KEY,
    reference         TEXT NOT NULL UNIQUE,
    idempotency_key   TEXT NOT NULL,
    request_hash      TEXT NOT NULL DEFAULT '', -- reuse with different data => conflict
    customer_id       BIGINT NOT NULL REFERENCES app_user(id),
    agent_id          BIGINT NULL REFERENCES app_user(id),
    biller_service_id INTEGER NULL,             -- FK to 020.biller_services.id, added later
    status            TEXT NOT NULL DEFAULT 'INITIATED'
                      CHECK (status IN (
                          'INITIATED', 'FUNDS_HELD', 'SENT_TO_BILLER', 'COMPLETED',
                          'FAILED', 'UNKNOWN', 'REJECTED', 'REFUNDED')),
    failure_reason    TEXT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    account_ref       TEXT NOT NULL,
    bill_amount       NUMERIC(14,2) NOT NULL CHECK (bill_amount > 0),
    fee_amount        NUMERIC(14,2) NOT NULL DEFAULT 0.00 CHECK (fee_amount >= 0),
    total_amount      NUMERIC(14,2) NOT NULL CHECK (total_amount >= 0),
    CONSTRAINT wallet_payment_idempotency UNIQUE (customer_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_wallet_payment_customer ON wallet_payment(customer_id);
CREATE INDEX IF NOT EXISTS idx_wallet_payment_status ON wallet_payment(status);

CREATE TABLE IF NOT EXISTS wallet_payment_state_change (
    id          BIGSERIAL PRIMARY KEY,
    payment_id  BIGINT NOT NULL REFERENCES wallet_payment(id) ON DELETE CASCADE,
    from_status TEXT NULL,
    to_status   TEXT NOT NULL,
    cause       TEXT NOT NULL,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_wallet_payment_state_change_payment
    ON wallet_payment_state_change(payment_id);

CREATE TABLE IF NOT EXISTS retry_task (
    id          BIGSERIAL PRIMARY KEY,
    payment_id  BIGINT NOT NULL REFERENCES wallet_payment(id) ON DELETE CASCADE,
    attempt_no  INTEGER NOT NULL CHECK (attempt_no BETWEEN 1 AND 3),
    scheduled_at TIMESTAMPTZ NOT NULL,
    status      TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'DONE', 'NO_ANSWER')),
    UNIQUE (payment_id, attempt_no)
);

CREATE INDEX IF NOT EXISTS idx_retry_task_payment ON retry_task(payment_id);

CREATE TABLE IF NOT EXISTS refund_request (
    id              BIGSERIAL PRIMARY KEY,
    payment_id      BIGINT NOT NULL REFERENCES wallet_payment(id),
    requested_by    BIGINT NOT NULL REFERENCES app_user(id),
    reason          TEXT NOT NULL,
    decided_by      BIGINT NULL REFERENCES app_user(id),
    decision_reason TEXT NULL,
    decided_at      TIMESTAMPTZ NULL,
    status          TEXT NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED'))
);

CREATE INDEX IF NOT EXISTS idx_refund_request_payment ON refund_request(payment_id);

-- ---------- Ledger (holds are held_delta, no separate holds table) ----------
CREATE TABLE IF NOT EXISTS ledger_entry (
    id               BIGSERIAL PRIMARY KEY,
    wallet_id        BIGINT NOT NULL REFERENCES wallet(id),
    payment_id       BIGINT NULL REFERENCES wallet_payment(id),
    entry_type       TEXT NOT NULL CHECK (entry_type IN (
                         'TOPUP', 'HOLD', 'RELEASE', 'CAPTURE', 'REFUND', 'COMMISSION')),
    reference        TEXT NOT NULL DEFAULT '',
    description      TEXT NULL,
    created_by       BIGINT NULL REFERENCES app_user(id),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    available_delta  NUMERIC(14,2) NOT NULL,
    held_delta       NUMERIC(14,2) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ledger_wallet ON ledger_entry(wallet_id);
CREATE INDEX IF NOT EXISTS idx_ledger_payment ON ledger_entry(payment_id);

-- ---------- Blocks, audit and runtime config ----------
CREATE TABLE IF NOT EXISTS account_block (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES app_user(id),
    blocked_by    BIGINT NULL REFERENCES app_user(id),
    reason        TEXT NOT NULL,
    blocked_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    blocked_until TIMESTAMPTZ NULL,
    active        BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_account_block_user ON account_block(user_id);

CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL PRIMARY KEY,
    action      TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    reason      TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    actor_id    BIGINT NULL REFERENCES app_user(id) -- NULL = system
);

CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_type, entity_id);

CREATE TABLE IF NOT EXISTS config_setting (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_by  BIGINT NOT NULL REFERENCES app_user(id),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMIT;
