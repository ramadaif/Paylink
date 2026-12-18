# ADR 003: Payment lifecycle and fraud-check chain

Status: Accepted
Date: 2026-12-18
Author: Member 1

> Note: this file is numbered 003 for Member 1's design record. Another
> branch (`feature/adr`) also has an ADR 003 about data ownership; the
> distinct filename keeps both records when the branches are merged.

## Context

Payment Processing has to enforce two rules that are easy to break by
accident:

1. **A payment may only follow the published life cycle.** From
   `SentToBiller` the biller may confirm (`Completed`), refuse (`Failed`)
   or time out (`Unknown`), but a `Completed` payment can never move to
   `Failed`, and `Unknown` must never be refunded automatically: the money
   stays held until we know whether the biller received it. Support needs
   the full transition history, with timestamps, to answer complaints.
2. **Fraud rules are a sequence of independent checks** (blocked account,
   single-payment limits, daily limit, velocity). The first rule that
   rejects must stop the chain, and none of the numbers may be hard-coded
   because an admin changes them through `FraudConfigStore` without a
   redeploy.

Both rules are cross-cutting: almost every payment path touches them. If
they are written as `if/elif` blocks inside `PaymentService.pay`, a new
state or a new fraud rule means editing the same large method and
re-testing every scenario.

## Options considered

### Option A: a `status: str` field and `if` blocks in the service

- Pros: fewest files; a beginner can read the method top to bottom.
- Cons: every caller can assign any string; invalid transitions such as
  `Completed -> Failed` are only prevented if every branch remembers to
  check. The list of allowed states lives in comments instead of code,
  and adding a rule means editing the payment method itself.

### Option B: enum with a central transition table

- Pros: all allowed transitions visible in one table; easy to test all
  64 state pairs (8 x 8).
- Cons: the service still decides what to do after each transition
  (hold, capture, release, notify); branching grows as states grow, and a
  transition table alone does not stop an invalid method call at the
  source.

### Option C (chosen): State pattern + Chain of Responsibility

- The **State pattern** puts the allowed events on the state object that
  owns them (`app/payments/state.py`). `Payment` delegates
  `biller_confirmed()`, `biller_refused()` and the other events to
  `self._state`; an undefined event calls `PaymentState._invalid()` and
  raises `InvalidTransition`. Every accepted change appends a
  `Transition(from_state, event, to_state)` to `payment.history`.
- The **Chain of Responsibility** puts each fraud rule in its own
  `FraudCheck` subclass (`app/fraud/chain.py`). `handle()` calls `check()`
  and only forwards to `_next` when the check passed; a rule raises
  `FraudRejected(reason)` and stops the chain. `build_default_chain()`
  wires `BlockedAccountCheck -> SingleLimitCheck -> DailyLimitCheck ->
  VelocityCheck`.
- The two patterns stay behind the existing public interfaces:
  `PaymentService.pay()` builds a `PaymentContext`, calls
  `_fraud_for_request().handle(context)`, then drives the same payment
  object through `funds_held()`, `send_to_biller()` and so on. Nothing
  outside `app/payments` and `app/fraud` knows how the rules are stored.

## Decision

Use Option C. The state objects, not the service, own the legal
transitions; the fraud checks, not one big function, own the rejection
reasons. Both are constructed per request so the latest values from
`FraudConfigStore` are used immediately while a payment already in
progress keeps the config snapshot it started with.

The concrete life cycle is:

| State | Allowed events |
|---|---|
| `Initiated` | `funds_held`, `reject` |
| `FundsHeld` | `send_to_biller` |
| `SentToBiller` | `biller_confirmed`, `biller_refused`, `timeout` |
| `Unknown` | `biller_confirmed`, `biller_refused` (no `refund`) |
| `Failed` | `refund` |
| `Completed`, `Rejected`, `Refunded` | final, no events |

The `Unknown` rule is deliberate: re-query at 1, 5 and 15 minutes, or
let support confirm/refuse, before any money moves. A refund of a
`Completed` payment is a separate `RefundRequest`, approved by support;
it writes a new `REFUND` ledger entry and does **not** change the payment
state, because `Completed` is final.

## Consequences

Positive

- Invalid transitions are refused at the call site; a final state stays
  final even if a new caller forgets to check.
- `payment.history` is the support-facing audit of the state life cycle
  and is produced by the one method that can change state (`_go`).
- Adding a fraud rule is a new `FraudCheck` class plus one `set_next`
  call; existing checks are untouched (open/closed principle).
- Short-circuiting means an account blocked by velocity never reaches
  the biller and never has funds held; the reason is explicit
  (`ACCOUNT_BLOCKED`, `VELOCITY_EXCEEDED`, ...).
- Tests are small and local: `tests/test_payment_state.py` checks every
  state pair, and `tests/test_fraud.py` checks each reason independently.

Negative / risks

- More classes than a single `if/elif` method; the reader must follow
  delegation from `Payment` to its current state.
- The chain is ordered by convention in `build_default_chain()`; adding
  a check in the wrong position can change which reason a payment gets.
- The in-memory objects lose their history on restart until the SQL
  tables in `migrations/010_wallet_payments.sql` are wired into the
  services. The interfaces stay the same when that happens.

## Related

- ADR 001: hexagonal modular monolith (this module is the payment core).
- ADR 002: synchronous money path; notifications stay outside the chain.
- `docs/patterns/state-payment.md`
- `docs/patterns/chain-of-responsibility-fraud.md`
