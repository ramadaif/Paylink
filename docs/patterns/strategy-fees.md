# Pattern note: Strategy pattern for biller fees

**Author:** Member 3
**Pattern:** Strategy (behavioural)
**Code:** `app/fees/`

## 1. Problem

Every biller charges a different fee, and the rule changes over time:

- Electricity and water: fixed 2.50 EGP.
- Mobile top-up: 1.5% of the amount, with a minimum of 1 EGP.
- Internet: 2 EGP up to 200 EGP, 4 EGP above 200 EGP.
- A promotion makes the fee 0 for one chosen biller between two dates.
- An agent earns a commission of 40% of the fee.
- All money is `Decimal`, and the business numbers must live in configuration, not inside logic.

If we write one `calculate_fee` function with `if biller == ... / elif ...`, every new
biller or fee change means editing the same function. The rules for mobile, internet and
fixed fees are tangled together, and changing the mobile minimum can break internet by
accident.

## 2. Code before (naive version)

```python
from datetime import date
from decimal import Decimal


def calculate_fee(biller: str, amount: Decimal, today: date) -> Decimal:
    if biller in ("electricity", "water"):
        fee = Decimal("2.50")
    elif biller == "mobile":
        fee = max(amount * Decimal("0.015"), Decimal("1.00"))
    elif biller == "internet":
        fee = Decimal("2.00") if amount <= Decimal(200) else Decimal("4.00")
    else:
        raise ValueError(f"Unknown biller: {biller}")

    # promotion
    if PROMO_BILLER == biller and PROMO_START <= today <= PROMO_END:
        fee = Decimal("0.00")
    return fee


def calculate_commission(fee: Decimal) -> Decimal:
    return (fee * Decimal("0.40")).quantize(Decimal("0.01"))
```

Problems with the code before:

1. Business numbers (`2.50`, `0.015`, `200`, `0.40`) are buried in the logic.
2. One long function holds three unrelated algorithms.
3. Adding a new fee rule means editing working code and re-testing every biller.
4. The promotion and commission concerns are mixed with the fee algorithm.
5. Testing the internet tier means calling the same big function as everything else.

## 3. The AI refactoring prompt and its answer

**Prompt sent to the AI:**

> Refactor the fee calculation into the Strategy pattern. One class per fee rule
> (`FixedFee`, `PercentageFee`, `TieredFee`) with a common
> `calculate(amount: Decimal) -> Decimal` method. Move all business numbers into
> `app/fees/config.py` and use `Decimal`, never float. Keep `calculate_fee(biller, amount, today)`
> and `calculate_commission(fee)` as the service API, and keep the promotion zero-fee
> check in the service, outside the strategies.

**Summary of the AI answer:**

- An abstract `FeeStrategy` with an abstract `calculate(amount)` method.
- `FixedFee` returns the fixed fee from config.
- `PercentageFee` multiplies by the rate, rounds to 2 decimals with `ROUND_HALF_UP`,
  and applies the minimum with `max`.
- `TieredFee` compares the amount with the threshold and returns the low or high fee.
- A `STRATEGIES` dictionary in the service maps each biller name to a strategy object.
- `calculate_fee` checks the promotion dates first, then delegates to the strategy.
- `calculate_commission` multiplies the fee by 40% and quantizes to 2 decimals.

## 4. My critique

**Accepted:**

- The Strategy pattern itself: each algorithm is its own small class with the same
  interface, so `calculate_fee` only chooses the strategy instead of knowing the formulas.
- Putting every number in `config.py`, so changing the fixed fee or threshold is one edit.
- Keeping the promotion in the service, not inside the strategies. That way the
  promotion works for any fee type and stays easy to test by passing `today`.
- Using `quantize` with `ROUND_HALF_UP` for percentage fees, so rounding is explicit.
- Mapping by *fee type* (not by biller) because electricity and water share one `FixedFee`.

**Changed after review:**

- The AI wrote whole numbers as `Decimal("200")`. `ruff` rejected it with `FURB157`.
  I changed whole numbers to `Decimal(200)` and kept decimals like `Decimal("2.50")`.
- I checked that `PercentageFee` rounds *before* applying the minimum, so
  `1.5% of 100 = 1.50` and `1.5% of 10 = 0.15 -> max(0.15, 1.00) = 1.00`, which matches
  the rules and the tests.

**Limitation to know in the viva:**

- The `fee_rules` table exists in the migrations, but at the moment the values are read
  from `config.py`; the table is ready for a later admin screen. Saying "the rules are
  config-driven" is accurate.
- Adding a biller that uses an existing fee type is a one-line change in `STRATEGIES`.
  A brand-new fee *type* needs a new class, but no existing strategy class is edited
  (open/closed principle).

## 5. Final code

`app/fees/config.py`

```python
from decimal import Decimal

FIXED_FEE = Decimal("2.50")
TOPUP_RATE = Decimal("0.015")
TOPUP_MIN = Decimal("1.00")
INTERNET_THRESHOLD = Decimal(200)
INTERNET_LOW = Decimal("2.00")
INTERNET_HIGH = Decimal("4.00")
COMMISSION_RATE = Decimal("0.40")

# Set biller, start and end (datetime.date) to run a promotion.
PROMOTION = {"biller": None, "start": None, "end": None}
```

`app/fees/strategies.py`

```python
from abc import ABC, abstractmethod
from decimal import ROUND_HALF_UP, Decimal

from app.fees import config


class FeeStrategy(ABC):
    @abstractmethod
    def calculate(self, amount: Decimal) -> Decimal:
        """Return the service fee for this amount."""


class FixedFee(FeeStrategy):
    def calculate(self, amount: Decimal) -> Decimal:
        return config.FIXED_FEE


class PercentageFee(FeeStrategy):
    def calculate(self, amount: Decimal) -> Decimal:
        fee = (amount * config.TOPUP_RATE).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return max(fee, config.TOPUP_MIN)


class TieredFee(FeeStrategy):
    def calculate(self, amount: Decimal) -> Decimal:
        if amount <= config.INTERNET_THRESHOLD:
            return config.INTERNET_LOW
        return config.INTERNET_HIGH
```

`app/fees/service.py`

```python
from datetime import date
from decimal import Decimal

from app.fees import config
from app.fees.strategies import FeeStrategy, FixedFee, PercentageFee, TieredFee

STRATEGIES: dict[str, FeeStrategy] = {
    "electricity": FixedFee(),
    "water": FixedFee(),
    "mobile": PercentageFee(),
    "internet": TieredFee(),
}


def _promotion_active(biller: str, today: date) -> bool:
    promo = config.PROMOTION
    return (
        promo["biller"] == biller
        and promo["start"] is not None
        and promo["end"] is not None
        and promo["start"] <= today <= promo["end"]
    )


def calculate_fee(biller: str, amount, today: date | None = None) -> Decimal:
    today = today or date.today()
    if _promotion_active(biller, today):
        return Decimal("0.00")
    return STRATEGIES[biller].calculate(Decimal(str(amount)))


def calculate_commission(fee: Decimal) -> Decimal:
    return (fee * config.COMMISSION_RATE).quantize(Decimal("0.01"))
```

Tests: `tests/test_fees.py` (7 tests): fixed electricity/water, mobile percentage,
mobile minimum, internet tiers, promotion inside/outside dates, 40% commission.
The failing tests were committed (`dc4bb5e`) before the implementation (`0d8f07e`).

## 6. Folder mapping

| File | Role in the pattern |
|---|---|
| `app/fees/config.py` | Business numbers and promotion settings (no logic). |
| `app/fees/strategies.py` | `FeeStrategy` (abstract strategy) and the three concrete strategies. |
| `app/fees/service.py` | Context: picks a strategy from `STRATEGIES`, applies the promotion, computes commission. |
| `tests/test_fees.py` | One test per rule; promotion tested with fixed dates. |
| `migrations/030_fees_commissions_notifications.sql` | `fee_rules` and `commissions` tables for storing rules and agent commissions. |
