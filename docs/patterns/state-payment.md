# Pattern note: State pattern for the payment life cycle

**Author:** Member 1
**Pattern:** State (behavioural)
**Code:** `app/payments/state.py`

## 1. Problem

A payment moves through `Initiated -> FundsHeld -> SentToBiller` and then
to `Completed`, `Failed` or `Unknown`. `Unknown` later resolves to
`Completed` or `Failed`, and `Failed` can become `Refunded`. Two rules
make this more than a status field:

- Only some events are legal in each state; `Completed`, `Rejected` and
  `Refunded` are final, and `Unknown` is **not** allowed to refund
  automatically because we do not yet know if the biller got the money.
- Support must see every transition with its timestamp, so state changes
  need one controlled place that records history.

If each service method does `if payment.status == "..."`, the next
developer can set any string and skip the check. The allowed transitions
then live in scattered branches instead of one place.

## 2. Code before (naive version)

```python
def biller_confirmed(payment):
    if payment.status == "SentToBiller":
        payment.status = "Completed"
        wallet.capture(...)
    else:
        # forget this check and a Completed payment can be changed again
        payment.status = "Completed"


def biller_refused(payment):
    if payment.status == "SentToBiller":
        payment.status = "Failed"
        wallet.release(...)
```

Problems with the code before:

1. Any code can assign `payment.status`; there is no single gate.
2. The list of legal states is in comments and `if` statements, not in
   the data structure.
3. History has to be appended by every caller separately, so some
   transitions are missing.
4. Adding `Unknown` means finding and editing every method that checks
   the status string.
5. Testing all 8 x 8 state pairs means driving the whole service.

## 3. The AI refactoring prompt and its answer

**Prompt sent to the AI:**

> Refactor the payment status string into the State pattern. One class
> per state (`Initiated`, `FundsHeld`, `SentToBiller`, `Unknown`,
> `Failed`, `Completed`, `Rejected`, `Refunded`) with a shared base that
> rejects any undefined event with `InvalidTransition`. `Payment` must
> delegate every event to its current state, and the one method that
> changes state must append a `Transition` record to a history list.
> `Unknown` may confirm or refuse but must not refund. Keep the public
> calls `payment.funds_held()`, `send_to_biller()`, `biller_confirmed()`,
> `biller_refused()`, `timeout()` and `refund()` unchanged.

**Summary of the AI answer:**

- `PaymentState` base class: `_invalid(event)` raises
  `InvalidTransition`, and every event method defaults to that.
- Concrete states override only their legal events and call
  `p._go(NewState(), "event_name")`.
- `Payment._go()` is the only writer: it appends `Transition(old, event,
  new)` and swaps `_state`.
- Final states override nothing, so every event falls through to
  `_invalid()`.
- `Payment.state_name` exposes the name for the API without exposing
  the state object.

## 4. My critique

**Accepted:**

- Undefined events are refused by the base class, so a new state does
  not have to remember a list of forbidden events.
- One `_go()` writer gives us history for free; support can read
  `payment.history` instead of reconstructing it from logs.
- Delegation keeps the service readable: `payment.biller_confirmed()`
  says what happened without a chain of conditions.
- `Unknown` deliberately has no `refund()` override: money stays held
  until re-query, reconciliation or a support decision.

**Changed after review:**

- Added `fee` to `Payment` and the `total` property so the wallet hold
  uses `amount + fee`; the state classes only decide transitions, they
  do not recalculate money.
- Refund approval is a separate `RefundRequest` in
  `app/payments/service.py`. It credits a `REFUND` ledger entry but does
  not call `payment.refund()` on a `Completed` payment, because
  `Completed` is final (FR-27 Scenario 2).
- Added `confirm()` and `refuse()` on `PaymentService` to resolve an
  `Unknown` payment through its existing state events, so support does
  not bypass the state machine.

**Limitation to know in the viva:**

- History is still in memory; it is lost on restart until the
  `wallet_payment_state_change` table in migration 010 is wired in. The
  `Transition` records already have the shape needed for that table.
- The state classes only *allow* transitions. Wallet side effects (hold,
  capture, release) stay in `PaymentService`, where the order is easy to
  test and the money invariant has one owner.

## 5. Final code

`app/payments/state.py` (core shape):

```python
class PaymentState:
    name = "Base"

    def _invalid(self, event: str):
        raise InvalidTransition(f"{event} is not allowed from {self.name}")

    def biller_confirmed(self, p: Payment): self._invalid("biller_confirmed")
    def biller_refused(self, p: Payment): self._invalid("biller_refused")
    def refund(self, p: Payment): self._invalid("refund")
    # ...other events also default to _invalid


class SentToBiller(PaymentState):
    name = "SentToBiller"

    def biller_confirmed(self, p): p._go(Completed(), "biller_confirmed")
    def biller_refused(self, p): p._go(Failed(), "biller_refused")
    def timeout(self, p): p._go(Unknown(), "timeout")


class Unknown(PaymentState):
    name = "Unknown"

    def biller_confirmed(self, p): p._go(Completed(), "biller_confirmed")
    def biller_refused(self, p): p._go(Failed(), "biller_refused")
    # مفيش refund هنا: الفلوس متتردّش غير بعد التأكد


class Completed(PaymentState):
    name = "Completed"  # نهائي


class Payment:
    def __init__(self, payment_id, amount, *, fee=Decimal("0.00"), ...):
        self._state: PaymentState = Initiated()
        self.history: list[Transition] = []

    @property
    def state_name(self) -> str:
        return self._state.name

    def _go(self, new_state, event):
        self.history.append(Transition(self._state.name, event, new_state.name))
        self._state = new_state

    def biller_confirmed(self): self._state.biller_confirmed(self)
    def biller_refused(self): self._state.biller_refused(self)
    # ...other events delegate the same way
```

Tests: `tests/test_payment_state.py` (allowed transitions, invalid
transitions, final states and history) and `tests/test_payment_service.py`
(funds held before the biller call, no refund on timeout).

## 6. Folder mapping

| File | Role in the pattern |
|---|---|
| `app/payments/state.py` | `PaymentState` (abstract state), the eight concrete states, `Transition` and the `Payment` context that delegates events. |
| `app/payments/service.py` | Client: drives the payment through events and owns the wallet side effects. |
| `docs/design/state-payment.puml` | Diagram of the same state machine. |
| `tests/test_payment_state.py` | One test per allowed/invalid transition and history check. |
| `migrations/010_wallet_payments.sql` | `wallet_payment_state_change` table ready for persisted history. |
