import threading
import time
from decimal import Decimal
from types import SimpleNamespace

from app.payments.wallet_service import (
    PAID,
    REFUSED,
    TIMEOUT,
    BillerResult,
    PaymentService,
)
from app.wallet.accounts import AccountService
from app.wallet.service import WalletService


class FakeBiller:
    def __init__(self, result=None):
        self.result = result or BillerResult(PAID)
        self.calls = []

    def pay(self, biller_id, reference, amount):
        self.calls.append(reference)
        return self.result


class FakeNotifier:
    def __init__(self):
        self.completed = []
        self.failed = []

    def payment_completed(self, account_id, payment_id):
        self.completed.append((account_id, payment_id))

    def payment_failed(self, account_id, reason):
        self.failed.append((account_id, reason))


class SlowWallet(WalletService):
    """بتبطّئ قراءة الرصيد علشان الـ race condition تظهر لو مفيش lock."""

    def available(self, w):
        value = super().available(w)
        time.sleep(0.01)
        return value


def make(biller=None, wallet_cls=WalletService, balance="1000.00"):
    accounts = AccountService()
    wallets = wallet_cls()
    notifier = FakeNotifier()
    biller = biller or FakeBiller()
    acc = accounts.register("sara@example.com")
    w = wallets.create_wallet(acc.id)
    wallets.top_up(w, Decimal(balance))
    svc = PaymentService(accounts, wallets, biller, notifier)
    return SimpleNamespace(svc=svc, accounts=accounts, wallets=wallets,
                           biller=biller, notifier=notifier, acc=acc, w=w)


def pay(s, key="k1", amount="350.00", fee="2.50"):
    return s.svc.pay(account_id=s.acc.id, wallet_id=s.w, idempotency_key=key,
                     biller_id="electro", amount=Decimal(amount), fee=Decimal(fee))


def run_in_threads(calls):
    results = [None] * len(calls)

    def worker(i, fn):
        results[i] = fn()

    threads = [threading.Thread(target=worker, args=(i, fn)) for i, fn in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_successful_payment_completes_and_charges_once():
    s = make()
    p = pay(s)
    assert p.state_name == "Completed"
    assert s.wallets.available(s.w) == Decimal("647.50")
    assert s.wallets.held(s.w) == Decimal("0.00")
    assert s.notifier.completed == [(s.acc.id, p.id)]


# ---------- Hard case 1: duplicate request ----------
def test_hard_case_1_duplicate_request_returns_first_result():
    s = make()
    first = pay(s, key="same")
    second = pay(s, key="same")
    assert second.id == first.id
    assert len(s.biller.calls) == 1
    assert s.wallets.available(s.w) == Decimal("647.50")  # خصم واحد بس


def test_hard_case_1_duplicates_arriving_at_the_same_time():
    s = make()
    results = run_in_threads([lambda: pay(s, key="same") for _ in range(5)])
    assert len({p.id for p in results}) == 1
    assert len(s.biller.calls) == 1
    assert s.wallets.available(s.w) == Decimal("647.50")


# ---------- Hard case 3: biller refuses ----------
def test_hard_case_3_biller_refuses_releases_hold_and_notifies():
    s = make(biller=FakeBiller(BillerResult(REFUSED, "INVALID_METER")))
    p = pay(s)
    assert p.state_name == "Refunded"
    assert s.wallets.available(s.w) == Decimal("1000.00")
    assert s.wallets.held(s.w) == Decimal("0.00")
    assert s.notifier.failed == [(s.acc.id, "INVALID_METER")]


# ---------- Hard case 4: two payments at once ----------
def test_hard_case_4_two_payments_at_once_only_one_succeeds():
    s = make(wallet_cls=SlowWallet, balance="400.00")
    results = run_in_threads([
        lambda: pay(s, key="a"),
        lambda: pay(s, key="b"),
    ])
    states = sorted(p.state_name for p in results)
    assert states == ["Completed", "Rejected"]
    rejected = next(p for p in results if p.state_name == "Rejected")
    assert rejected.reason == "INSUFFICIENT_FUNDS"
    assert s.wallets.available(s.w) == Decimal("47.50")  # عمره ما يبقى سالب
    assert s.wallets.held(s.w) == Decimal("0.00")


# ---------- باقي الحالات ----------
def test_blocked_account_is_rejected_without_touching_money():
    s = make()
    s.accounts.block(s.acc.id, reason="test")
    p = pay(s)
    assert p.state_name == "Rejected"
    assert p.reason == "ACCOUNT_BLOCKED"
    assert s.biller.calls == []
    assert s.wallets.available(s.w) == Decimal("1000.00")


def test_insufficient_funds_is_rejected():
    s = make(balance="100.00")
    p = pay(s)
    assert p.state_name == "Rejected"
    assert p.reason == "INSUFFICIENT_FUNDS"
    assert s.biller.calls == []


def test_biller_timeout_keeps_money_held_as_unknown():
    s = make(biller=FakeBiller(BillerResult(TIMEOUT)))
    p = pay(s)
    assert p.state_name == "Unknown"
    assert s.wallets.available(s.w) == Decimal("647.50")
    assert s.wallets.held(s.w) == Decimal("352.50")
    assert s.notifier.failed == []


def test_daily_limit_counts_previous_payments():
    s = make(balance="10000.00")
    assert pay(s, key="1", amount="2000.00", fee="0").state_name == "Completed"
    assert pay(s, key="2", amount="2000.00", fee="0").state_name == "Completed"
    p = pay(s, key="3", amount="1500.00", fee="0")  # 5500 > 5000
    assert p.state_name == "Rejected"
    assert p.reason == "DAILY_LIMIT_EXCEEDED"
