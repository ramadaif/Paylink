# ADR 002: How modules communicate

Status: Accepted
Date: 2026-12-18

## Context

PayLink is a modular monolith (Accounts and Wallet, Biller Catalog,
Payment Processing, Biller Integration, Fees and Commissions,
Notifications, Fraud Checks, Reconciliation). We must decide how modules
talk to each other. Two forces pull in different directions:

- The payment path (hold funds, call biller, confirm, credit fee and
  commission) moves money. It must be correct, ordered and easy to reason
  about (zero double charges, zero negative balances).
- Notifications and Reconciliation are side effects. They must never
  block or fail a payment (hard case 5: SMS provider down, payment still
  completes), and they are the modules the brief asks us to evolve to an
  event-driven style.

## Options considered

### Option A: Direct in-process calls through each module's public interface everywhere

- Pros: simplest; easy to debug; one transaction can cover wallet + ledger.
- Cons: Notifications and Reconciliation become coupled to Payment
  Processing; a slow or failing SMS call can slow or break a payment;
  cannot scale or deploy them separately.

### Option B: In-process event bus everywhere

- Pros: decouples modules; no new infrastructure.
- Cons: events are lost if the process crashes; no retry or durability;
  money steps become harder to follow and to keep atomic.

### Option C: Message broker (RabbitMQ in docker compose) everywhere

- Pros: full decoupling, durable, independently scalable.
- Cons: money-critical steps become eventually consistent and harder to
  keep correct; much more operational and testing cost; overkill for a
  tightly coupled payment flow.

### Option D (chosen): Hybrid

- Synchronous calls through public interfaces on the money path:
  Payment Processing -> Fraud Checks -> Fees -> Wallet -> Biller Integration.
- Asynchronous events through the broker for side effects:
  Payment Processing publishes `PaymentCompleted`, `PaymentFailed` and
  `PaymentUnknown`; Notifications and Reconciliat\ion subscribe.

## Decision

Use Option D. Modules never import each other's internals; they use only
the public interface (service class or event contract) of the other
module. The payment state change and the event record are written in the
same database transaction (outbox pattern), and a publisher sends the
event to the broker afterwards, so an event is never lost and never sent
for a payment that rolled back.

## Consequences

Positive

- A broker or SMS outage cannot fail or delay a payment (hard case 5).
- Notifications retry (3 times, then "undelivered") lives entirely in
  its consumer.
- Observer pattern is realised by the publish/subscribe contract.
- Adding a biller touches only Biller Integration and configuration
  (hard case 8).

Negative / risks

- Delivery is at-least-once, so every consumer must be idempotent
  (deduplicate by event id). This matches our idempotency design for
  payments and TopUpNet callbacks (hard case 6).
- Notifications may arrive seconds after completion (eventual consistency).
- One more container to run and monitor (the broker); the health check
  must include it.

## Related

- ADR 001: architecture style (modular monolith evolving Notifications
  and Reconciliation to event-driven)
- ADR 003: data ownership (each module owns its tables)
