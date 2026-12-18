# ADR 001: Architecture style

Status: Accepted
Date: 2026-12-18

## Context

PayLink is a bill-payment and wallet backend built by a small student team
in two phases. The brief requires a **layered or hexagonal modular
monolith in Phase 1** and then an **event-driven evolution of
Notifications and Reconciliation** through a message broker running in
Docker Compose. The rest of the system can stay synchronous.

Forces that matter most:

- **Correctness of money.** Holding, capturing and releasing funds is the
  core of the product. A payment that is charged twice, or charged for a
  bill the biller never received, breaks trust (hard cases 1–4, 6, 7).
- **Modifiability.** Adding a biller must touch only Biller Integration
  and configuration (hard case 8, NFR modifiability).
- **Failure isolation.** A slow or down SMS/broker must never fail or
  delay a payment (hard case 5).
- **Team and deadline.** A handful of developers, a few weeks, one
  laptop for the demo, Docker Compose as the deployment target.

## Options considered

### Option A: Classic layered monolith

One Spring/FastAPI-style process with `controllers -> services ->
repository`, one shared database, no ports or adapters.

- Pros: fastest first draft; one deployable; simple local development.
- Cons: modules tend to read each other's tables directly; swapping a
  biller protocol or an SMS provider means editing the core services;
  side effects (notifications, reconciliation) sit inline in the payment
  path; there is no seam for evolving them independently.

### Option B: Microservices from day one

Separate services for Accounts & Wallet, Biller Catalog, Payment
Processing, Biller Integration, Fees, Notifications, Fraud and
Reconciliation, each with its own database and a message broker in
between everything.

- Pros: independent deployment and scaling; strong physical boundaries.
- Cons: a distributed transaction is needed for hold → send → capture →
  commission; the team would spend its time on contracts, retries,
  tracing and local orchestration instead of the payment rules; the
  laptop demo becomes heavy; over-engineering for Phase 1, and the brief
  explicitly asks for an event-driven evolution *later*.

### Option C (chosen): Hexagonal modular monolith with an event-driven edge

One deployable FastAPI process organised as modules, with **ports and
adapters** for every external system, and a **message broker used only
for the side-effect modules** (Notifications, Reconciliation).

- Internal structure per module (e.g. `app/payments`, `app/fees`,
  `app/notifications`, `app/billers`, `app/wallet`, `app/reconciliation`):
  `router.py` (HTTP adapter) -> `service.py` (domain logic) ->
  `store.py` / repository (persistence port).
- External billers are behind a `BillerAdapter` protocol
  (`app/billers/adapters/base.py`); concrete adapters are XML/REST
  implementations (`electroco.py`, `aquaco.py`, `topupnet.py`) selected
  by `BillerAdapterFactory` from `app/billers/config.py`. Adding a biller
  is a new adapter file + one config entry.
- Money path is **synchronous** through public module interfaces:
  Payment Processing -> Fraud Checks -> Fees -> Wallet -> Biller
  Integration, so a hold/capture can be reasoned about in one call
  sequence and tested deterministically.
- Side effects are **asynchronous**: Payment Processing publishes
  `PaymentCompleted` / `PaymentFailed` / `PaymentUnknown` events through
  `app/notifications/broker.py` to RabbitMQ; Notifications
  (`app/notifications/service.py`, Observer pattern with 3 retries) and
  Reconciliation subscribe. A broker or SMS outage returns `False` /
  `undelivered` and never fails the payment.
- Deployment: `docker-compose.yml` runs app, PostgreSQL, RabbitMQ and the
  biller mocks; CI builds and tests on every push and deploys on `main`
  with a health check and rollback.

## Trade-offs of the chosen option

| Concern | Option A | Option B | Option C (chosen) |
|---|---|---|---|
| Money-path correctness | Easy, but invariants leak across modules | Hard: distributed transactions, eventual consistency | Synchronous calls keep hold/capture easy to reason about |
| Adding a biller | Touches core services | New service + contract | New adapter + config entry only |
| Side-effect isolation | None (inline) | Strong | Strong for Notifications/Reconciliation via broker |
| Operational cost | Low | High | Low: one app + Compose stack |
| Evolution path | Rewrite to decouple | Already distributed | Notifications/Reconciliation can be split out later behind the same events |

## Quality analysis: performance, availability, modifiability

**Performance.** The customer-facing path is a small number of
in-process calls plus two network hops (biller, database); there is no
broker in the critical path, so notification latency never adds to
payment latency. The known slow spot is the biller call: ElectroCo can
take ~12 s while the timeout is 10 s, so Payment Processing marks the
payment `Unknown` and re-queries at 1, 5 and 15 minutes rather than
blocking the request handler. In-memory stores are used for Phase 1
tests; the Postgres path keeps the same service interfaces.

**Availability.** Payments survive the failure of non-critical
components: if RabbitMQ or the SMS provider is down the publisher logs
and returns `False`, the notification is retried up to 3 times and then
marked `undelivered` (hard case 5). If a biller does not answer in time
the payment is `Unknown`, never silently completed or refunded; the
three re-queries resolve it to `Completed` or `Refunded`. The single
process is a single point of failure until the event-driven edge is
split; the Compose health checks and the deploy script's automatic
rollback cover local deployment.

**Modifiability.** Each module is replaceable behind an interface:
biller protocol changes are isolated to an adapter (the ElectroCo v2
change touches only `app/billers/adapters/electroco_v2.py` and its
config entry), fee rules are Strategy classes in `app/fees/strategies.py`
with all numbers in `app/fees/config.py`, notification channels are
Observer implementations. The cost is more files and indirection than a
single-file script, and the synchronous module interfaces must stay
stable; the benefit is that adding a biller or a notification channel
does not require editing Payment Processing.

## Consequences

- The modular monolith stays the unit of deployment in Phase 1;
  Notifications and Reconciliation are already message-driven and can be
  moved out of process later without changing Payment Processing.
- Module boundaries are enforced by convention and review (public
  service interfaces, no cross-module table access; see ADR 003), not by
  the network.
- The broker is an availability dependency for notification delivery
  only, never for payments.

## Related

- ADR 002: how modules communicate (hybrid: synchronous money path,
  asynchronous events for side effects)
- ADR 003: data ownership
