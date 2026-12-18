# Pattern note: Adapter and Factory for biller integrations

**Author:** Member 2
**Patterns:** Adapter (structural) + Factory (creational)
**Code:** `app/billers/adapters/`, `app/billers/factory.py`, `app/billers/config.py`

## 1. Problem

PayLink talks to billers that each speak a different language:

- **ElectroCo:** REST + JSON, fast, inquiry by meter number. In Phase 2 it moves to v2:
  new field names, amounts in piasters, and every request must be signed.
- **AquaCo:** SOAP-style XML, 2 to 4 seconds, numeric `ResultCode` errors,
  and it rejects payments above the bill amount.
- **TopUpNet:** REST + JSON, asynchronous. It answers "accepted" first and calls our
  callback later with "success" or "failed".

Payment Processing must not know any of this. It needs one question answered:
*did the biller confirm, refuse, accept for later, or not answer in time?*
Adding a biller must touch only Biller Integration and configuration
(hard case 8, NFR Modifiability).

## 2. Code before (naive version)

```python
def send_to_biller(biller: str, reference: str, account_ref: str, amount: Decimal):
    if biller == "electroco":
        r = httpx.post(ELECTRO_URL + "/payments",
                       json={"reference": reference, "meter_number": account_ref,
                             "amount": str(amount)}, timeout=10)
        return "OK" if r.json()["status"] == "paid" else "FAIL"
    elif biller == "aquaco":
        xml = f"<PayWaterBill><BillNumber>{account_ref}</BillNumber>..."
        r = httpx.post(AQUA_URL + "/payments", content=xml, timeout=10)
        return "OK" if "<ResultCode>0</ResultCode>" in r.text else "FAIL"
    elif biller == "topupnet":
        r = httpx.post(TOPUP_URL + "/payments", json={...}, timeout=10)
        return "OK"
    raise ValueError("unknown biller")
```

Problems with the code before:

1. Protocol details (JSON fields, XML tags, error codes) sit inside payment logic.
2. Only two outcomes: a timeout and a refusal both become `FAIL`, so a slow biller
   would release the hold. That breaks the life cycle (`Unknown` must keep money held).
3. TopUpNet "accepted" is reported as `OK`, so the payment would complete before the
   real answer arrives.
4. Adding a biller or the ElectroCo v2 change means editing Payment Processing.
5. It cannot be tested without real HTTP servers.


## 3. The AI refactoring prompt and its answer

**Prompt sent to the AI:**

> Implement Member 2 for PayLink in a simple way: create ElectroCo and TopUpNet adapters and a small factory.
> The adapter should expose `pay()` and `query()` and return a simple result status (CONFIRMED/ACCEPTED/TIMEOUT/REFUSED/ERROR).
> Handle the 10-second timeout as TIMEOUT so the payment becomes UNKNOWN and money stays held (no auto-refund).
> Add the ElectroCo v2 change request (renamed fields, amount in piasters, signed requests) isolated to the ElectroCo adapter/config only.
> Keep the payment/callback/reconciliation logic unchanged.

**Summary of the AI answer:**

- Created `ElectroCoAdapter` / `TopUpNetAdapter` with `pay()` and `query()` and a `get_biller_adapter(...)` factory that selects by biller name.
- Mapped HTTP timeout to `{"status": "TIMEOUT"}` so `pay_bill()` records `UNKNOWN`, keeps `held=True`, and schedules re-query (1/5/15 min) with no auto-refund.
- Implemented ElectroCo v2 inside the ElectroCo adapter (piasters conversion, renamed fields, HMAC signature header) and added a v2 mock/tests; the payment state machine stayed the same.

## 4. My critique

**Accepted:**

- One port, `BillerAdapter` in `app/billers/adapters/base.py`, with `inquire`, `pay`
  and `query_payment`. Payment Processing depends only on this interface.
- One result type, `BillerPayResult`, with five outcomes in `BillerResultStatus`:
  `CONFIRMED`, `REFUSED`, `ACCEPTED`, `TIMEOUT`, `ERROR`. `TIMEOUT` is separate from
  `REFUSED`, so a slow biller makes the payment `Unknown` and the money stays held
  (hard case 2). `ACCEPTED` keeps a TopUpNet payment waiting for its callback.
- Each adapter translates its own world: AquaCo maps `ResultCode` 12 / 21 / 22 / 24
  to clear refusal reasons (hard case 3); ElectroCo v2 converts EGP to piasters with
  `Decimal` and signs `METHOD|PATH|BODY` with HMAC-SHA256.
- `BillerAdapterFactory` builds the adapter from a `BillerConfig`
  (name, adapter type, base URL, timeout, options), read from `app/billers/config.py`.
  URLs and timeouts come from environment variables, not code.
- Every adapter accepts an injected `transport`, so tests run against the mock apps
  in-process without a network.
  
**Changed after review:**

- I changed `TopUpNetAdapter.pay()` to check HTTP status codes (5xx -> `ERROR`, 4xx -> `REFUSED`) instead of treating any non-accepted response as a normal refusal, because a server/network-side failure is different from a customer/biller refusal and should not be logged or handled the same way.

**Limitation to know in the viva:**

- An older adapter module (`app/billers/adapters_member2.py`, used by
  `app/payments/payments.py`) still exists beside the new `adapters/` package.
  The routers in `app/payments/router.py` use the new factory. Merging the two is
  the next clean-up.


## 4. My critique

**Accepted:**

- The factory keeps biller selection in one place, and adapters keep request/response mapping out of `pay_bill()`.
- The TIMEOUT -> UNKNOWN mapping preserves the hard-case-2 rule (money held, no auto-refund).
- The v2 change stayed inside the ElectroCo adapter/mock/tests, which matches the change-request isolation goal.

**Changed after review:**

- I changed `TopUpNetAdapter.pay()` to check HTTP status codes (5xx -> `ERROR`, 4xx -> `REFUSED`) instead of treating any non-accepted response as a normal refusal, because a server/network-side failure is different from a customer/biller refusal and should not be logged or handled the same way.

**Limitation to know in the viva:**

- Biller selection is still simple (by name, hard-coded URLs/env in the payments module) and not a full config/DB-driven registry.
- The adapter returns plain dicts (simple) instead of typed domain result objects.

## 5. Final code

```python
# app/billers/adapters/base.py
class BillerResultStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    REFUSED = "REFUSED"
    ACCEPTED = "ACCEPTED"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"


class BillerAdapter(Protocol):
    biller_name: str

    def inquire(self, account_ref: str) -> BillInquiryResult: ...
    def pay(self, *, reference: str, account_ref: str, amount: Decimal) -> BillerPayResult: ...
    def query_payment(self, *, reference: str) -> BillerPayResult: ...
```

```python
# app/billers/factory.py
@dataclass(frozen=True)
class BillerConfig:
    name: str
    adapter: str
    base_url: str
    timeout_seconds: float = 10.0
    options: dict[str, Any] | None = None


class BillerAdapterFactory:
    def for_biller(self, name):
        config = self.configs[name.lower()]
        if config.adapter in ("electroco", "electroco_v1"):
            return ElectroCoAdapter(config.base_url, config.timeout_seconds)
        elif config.adapter == "electroco_v2":
            secret = config.options.get("secret", "") if config.options else ""
            return ElectroCoV2Adapter(config.base_url, config.timeout_seconds, secret)
        elif config.adapter in ("topupnet", "topupnet_async"):
            return TopUpNetAdapter(config.base_url, config.timeout_seconds)
        elif config.adapter in ("aquaco", "aquaco_xml"):
            return AquaCoAdapter(config.base_url, config.timeout_seconds)
        raise KeyError(f"Unknown adapter type '{config.adapter}' for biller '{name}'")
```

```python
# app/payments/router.py (caller): knows only the port
adapter = factory.for_biller(biller.name)
result = adapter.pay(reference=ref, account_ref=account_ref, amount=bill_amount)
```

## 6. Where it lives

| Role | File |
| --- | --- |
| Port (interface + result types) | `app/billers/adapters/base.py` |
| Adapters | `app/billers/adapters/electroco.py`, `electroco_v2.py`, `aquaco.py`, `topupnet.py` |
| Factory | `app/billers/factory.py` |
| Configuration | `app/billers/config.py` |
| Mocks | `mocks/electroco/`, `mocks/electroco_v2/`, `mocks/aquaco/`, `mocks/topupnet/` |
| Tests | `tests/test_aquaco_adapter.py`, `test_electroco_adapter.py`, `test_electroco_v2.py`, `test_topupnet_callback.py` |
