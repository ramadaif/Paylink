# ADR 003: Data ownership

Status: Accepted
Date: 2026-12-18

## Context

PayLink modules (Accounts & Wallet, Biller Catalog, Payment Processing,
Biller Integration, Fees & Commissions, Notifications, Fraud Checks,
Reconciliation) share one PostgreSQL instance in local deployment
(`docker-compose.yml`, service `db`) and one database `paylink`. We must
decide who owns which data and how modules are allowed to read or change
another module's data. The choices determine whether an invariant such as
"available + held = top-ups − captured" or "a payment is never charged
twice" can be broken by a module reaching into a neighbour's tables.

## Options considered

### Option A: One shared schema, open access

Every module may read and write every table directly.

- Pros: simplest; any query or join is immediately available; no extra
  interfaces.
- Cons: nobody owns an invariant; a fee change can edit payment rows;
  reports couple to internal tables; a schema change breaks unrelated
  modules; testing requires the whole schema.

### Option B: Database per module

Each module has its own database (or server) and is reachable only
through its API or events.

- Pros: hardest possible boundary; independent schema evolution and
  scaling; aligns with a future microservice split.
- Cons: a single payment touches Wallet, Fees, Payment Processing and
  Biller Integration, so hold → capture → commission becomes a
  distributed transaction with sagas and compensation; reporting needs
  data duplication; local Compose and the team's deadline cannot absorb
  the operational cost for Phase 1.

### Option C (chosen): One database, schema-per-module table ownership

One PostgreSQL database, but every table is owned by exactly one module.
A module reads and writes only its own tables; it obtains other modules'
data through their public service interface or through events. Migrations
are additive, versioned SQL files in `migrations/`, applied once and
tracked in `schema_migrations` by `app/migrate.py` (called from the
FastAPI lifespan).

## Ownership map

| Module | Owns tables / data | Code |
|---|---|---|
| Accounts & Wallet | accounts, wallets, wallet ledger entries (TOPUP, HOLD, RELEASE, CAPTURE, COMMISSION) | `app/wallet/accounts.py`, `app/wallet/service.py` |
| Biller Catalog & Integration | biller catalog entries and active flags, biller configuration, callback logs | `app/billers/config.py`, `app/billers/store.py`, `app/billers/adapters/*` |
| Payment Processing | payments, payment status history (state transitions), idempotency keys, re-query results | `app/payments/models.py`, `app/payments/store.py`, `app/payments/service.py` |
| Fees & Commissions | `fee_rules`, commission rate/records (`commissions`) | `app/fees/*`, `migrations/030_fees_commissions_notifications.sql` |
| Notifications | `notifications` (channel, recipient, status, attempts) | `app/notifications/*`, `migrations/030_...sql` |
| Fraud Checks | velocity and daily-limit configuration and counters derived from payment history | `app/fees/limits.py`, `app/fees/config.py` |
| Reconciliation | settlement uploads, matched/difference reports (read-only view of payments and settlement files) | `app/reconciliation/service.py` |
| Audit | append-only audit records (on the wallet-payments branch) | `app/audit/log.py` |

Rules:

1. **No cross-module table access.** Payment Processing asks Fees for
   `calculate_fee(...)` and `calculate_commission(...)`; it never reads
   `fee_rules` itself. Wallet changes only through `WalletService`'s
   `hold` / `capture` / `release` / `credit_commission`. Reconciliation
   reads payment status through Payment Processing's interface and never
   updates a payment.
2. **Write invariants live in the owner.** Wallet balance is the sum of
   its ledger entries and never an editable column; payment state changes
   only through the allowed transition table; commission is written only
   on the `Completed` transition.
3. **Cross-module references are IDs.** Records refer to other modules by
   id/reference (`payment_id`, `wallet_id`, `account_id`, `agent_id`,
   `reference`), not by foreign keys into another module's internal
   tables.
4. **Schema changes are additive migrations.** Reviewed `.sql` files in
   `migrations/` with sequential names; no destructive edits to applied
   migrations.
5. **Reporting reads models.** Reconciliation and support views use their
   own report records or read-only interfaces, so internal table changes
   do not break them.

## Consequences

Positive

- Each invariant has one owner and one code path to test (wallet
  ledger, payment transitions, fee rules).
- Adding a biller or changing fee rules cannot corrupt payments or
  wallet rows.
- One database keeps the local Compose stack light and lets a payment's
  synchronous steps share a transaction boundary when moved to SQL.
- The ownership map is a clean seam if a module (e.g. Notifications or
  Reconciliation) is later split into its own service with its own
  database (ADR 002).

Negative / risks

- Cross-module reporting needs interfaces rather than ad-hoc SQL joins;
  if a report becomes expensive we add a read model owned by
  Reconciliation.
- Developers must respect the boundary by convention and code review —
  nothing in PostgreSQL physically blocks a wrong query.
- Phase 1 keeps some stores in memory (catalog, payments, callbacks)
  while migrations define the SQL tables; moving those stores onto
  PostgreSQL is an implementation change inside the owning module.

## Related

- ADR 001: architecture style (hexagonal modular monolith)
- ADR 002: how modules communicate (synchronous interfaces on the money
  path, events for side effects)
