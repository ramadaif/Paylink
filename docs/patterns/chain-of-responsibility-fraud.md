# Pattern note: Chain of Responsibility for fraud checks

**Author:** Member 1
**Pattern:** Chain of Responsibility (behavioural)
**Code:** `app/fraud/chain.py`, `app/fraud/config.py`

## 1. Problem

Every payment passes through four independent fraud rules:

- the account must not be blocked;
- the amount must be between the minimum and maximum single payment;
- the amount plus today's spend must stay under the daily limit for its
  verification level;
- an account must not make more than five payments in the velocity
  window (sixth payment is rejected and blocked for ten minutes).

Each rule can stop the payment with a different reason, and the admin
changes all the numbers at runtime through `FraudConfigStore`. Writing
the rules as one long function makes the order invisible and forces a
new edit for every added rule.

## 2. Code before (naive version)

```python
def check(context, config):
    if context.account_status == "blocked":
        return "ACCOUNT_BLOCKED"
    if context.amount < config.min_payment:
        return "BELOW_MINIMUM"
    if context.amount > config.max_payment:
        return "ABOVE_MAXIMUM"
    if context.spent_today + context.amount > config.daily_limit:
        return "DAILY_LIMIT_EXCEEDED"
    if context.payments_last_minute >= config.velocity_max_payments:
        return "VELOCITY_EXCEEDED"
    return None
```

Problems with the code before:

1. Adding a rule means editing the same function; the open/closed
   principle is broken.
2. The order is implicit and a reorder is easy to do by accident.
3. Testing one rule means setting up values that pass all the others.
4. The reason is a string returned through every layer instead of an
   exception raised at the rule that owns it.
5. Velocity needs an extra side effect (block the account for 10
   minutes) that does not belong in a return-value chain.

## 3. The AI refactoring prompt and its answer

**Prompt sent to the AI:**

> Refactor fraud validation into the Chain of Responsibility pattern.
> One `FraudCheck` class per rule with a `check(context)` method and a
> shared `handle(context)` that raises `FraudRejected` and stops when a
> check fails. Add `set_next()` so `build_default_chain()` can wire
> blocked-account, single-limit, daily-limit and velocity checks in that
> order. Put every number in `FraudConfig` and use `Decimal` for money.
> Keep the caller as a single `chain.handle(context)` call.

**Summary of the AI answer:**

- `FraudCheck` base class stores `_next`, calls `check(context)` and
  forwards to `_next.handle(context)` only when no exception was raised.
- `FraudRejected(reason)` carries the machine-readable reason back to
  `PaymentService`, which rejects the payment with that reason.
- Four subclasses: `BlockedAccountCheck`, `SingleLimitCheck`,
  `DailyLimitCheck` and `VelocityCheck`.
- `build_default_chain(config)` wires them with `set_next()` and returns
  the first handler.
- `PaymentContext` is a frozen dataclass, so a check cannot change the
  input of the next check.

## 4. My critique

**Accepted:**

- `handle()` short-circuits naturally: an exception stops the chain, so
  no later rule runs and no money is held.
- Each rule has one test and one reason; `tests/test_fraud.py` can build
  a context that isolates a single check.
- `FraudConfig` keeps numbers out of the logic, and the frozen dataclass
  is swapped (not mutated) by `FraudConfigStore.update()`.
- The caller stays simple: build a context, call `handle()`, catch
  `FraudRejected`.

**Changed after review:**

- `PaymentService` builds the chain from `FraudConfigStore.get()` for
  every request, so an admin `PUT /admin/fraud-config` takes effect on
  the next payment without a redeploy. A fixed chain object would have
  kept the old config forever.
- The velocity window (`velocity_window_seconds`) is read from the same
  store when counting previous payments, not hard-coded as 60 in the
  service.
- On `VELOCITY_EXCEEDED` the service calls
  `accounts.block(..., duration_minutes=config.velocity_block_minutes)`.
  `AccountService.status_of()` expires that block after ten minutes and
  writes an `ACCOUNT_UNBLOCKED` audit record, without a background job.
- A blocked account is checked again on each payment through
  `status_of()`, so a time-expired block stops rejecting payments.

**Limitation to know in the viva:**

- `PaymentContext` is assembled by `PaymentService` from its own state
  and wallet history. The chain does not query the database itself; a
  new rule that needs new data needs a new field on the context.
- The chain stops at the first failure. That is intentional for money
  safety, but it means a rejected payment reports only one reason.

## 5. Final code

`app/fraud/chain.py` (core shape):

```python
class FraudRejected(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class FraudCheck(ABC):
    def __init__(self):
        self._next: FraudCheck | None = None

    def set_next(self, nxt: FraudCheck) -> FraudCheck:
        self._next = nxt
        return nxt

    def handle(self, context: PaymentContext) -> None:
        self.check(context)          # بيرمي FraudRejected لو في مشكلة
        if self._next:
            self._next.handle(context)

    @abstractmethod
    def check(self, context: PaymentContext) -> None: ...


class SingleLimitCheck(FraudCheck):
    def __init__(self, config: FraudConfig):
        super().__init__()
        self.config = config

    def check(self, context):
        if context.amount < self.config.min_payment:
            raise FraudRejected("BELOW_MINIMUM")
        if context.amount > self.config.max_payment:
            raise FraudRejected("ABOVE_MAXIMUM")


def build_default_chain(config: FraudConfig | None = None) -> FraudCheck:
    config = config or FraudConfig()
    first = BlockedAccountCheck()
    first.set_next(SingleLimitCheck(config)) \
         .set_next(DailyLimitCheck(config)) \
         .set_next(VelocityCheck(config))
    return first
```

`app/payments/service.py` (client, simplified):

```python
def _fraud_for_request(self) -> FraudCheck:
    return self._fraud or build_default_chain(self._config_store.get())

try:
    self._fraud_for_request().handle(context)
except FraudRejected as e:
    if e.reason == "VELOCITY_EXCEEDED":
        self._accounts.block(
            account_id, e.reason, actor="fraud",
            duration_minutes=self._config_store.get().velocity_block_minutes,
        )
    return self._reject(payment, e.reason)
```

Tests: `tests/test_fraud.py` (one test per reason) and
`tests/test_fraud_config.py` (admin change takes effect on the next
payment and is audited).

## 6. Folder mapping

| File | Role in the pattern |
|---|---|
| `app/fraud/chain.py` | `FraudCheck` (handler), four concrete checks, `PaymentContext`, `FraudRejected` and `build_default_chain()` (client wiring). |
| `app/fraud/config.py` | `FraudConfig` (frozen numbers) and `FraudConfigStore` (runtime updates with audit). |
| `app/payments/service.py` | Client: builds the context, calls `handle()` and applies the velocity side effect. |
| `app/wallet/accounts.py` | Timed block used by the velocity rule (`block_until`, `status_of()`). |
| `tests/test_fraud.py` | One test for each handler's reason. |
| `tests/test_fraud_config.py` | Runtime configuration tests. |
