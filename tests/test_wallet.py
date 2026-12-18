from decimal import Decimal

import pytest

from app.wallet.service import InsufficientFunds, WalletService


def test_top_up_increases_available():
    ws = WalletService()
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("1000.00"))
    assert ws.available(w) == Decimal("1000.00")
    assert ws.held(w) == Decimal("0.00")


def test_hold_moves_money_from_available_to_held():
    ws = WalletService()
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("1000.00"))
    ws.hold(w, payment_id="p1", amount=Decimal("352.50"))
    assert ws.available(w) == Decimal("647.50")
    assert ws.held(w) == Decimal("352.50")


def test_hold_rejected_when_insufficient_funds():
    ws = WalletService()
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("100.00"))
    with pytest.raises(InsufficientFunds):
        ws.hold(w, payment_id="p1", amount=Decimal("352.50"))
    assert ws.available(w) == Decimal("100.00")


def test_release_returns_held_money():
    ws = WalletService()
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("1000.00"))
    ws.hold(w, "p1", Decimal("352.50"))
    ws.release(w, "p1")
    assert ws.available(w) == Decimal("1000.00")
    assert ws.held(w) == Decimal("0.00")


def test_capture_makes_charge_final():
    ws = WalletService()
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("1000.00"))
    ws.hold(w, "p1", Decimal("352.50"))
    ws.capture(w, "p1")
    assert ws.available(w) == Decimal("647.50")
    assert ws.held(w) == Decimal("0.00")