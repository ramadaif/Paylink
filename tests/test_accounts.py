import pytest

from app.wallet.accounts import AccountBlocked, AccountService


def test_new_customer_is_basic_and_active():
    svc = AccountService()
    acc = svc.register("sara@example.com")
    assert acc.verification_level == "basic"
    assert acc.status == "active"


def test_upgrade_to_verified():
    svc = AccountService()
    acc = svc.register("sara@example.com")
    svc.verify(acc.id)
    assert svc.get(acc.id).verification_level == "verified"


def test_block_and_unblock():
    svc = AccountService()
    acc = svc.register("sara@example.com")
    svc.block(acc.id, reason="suspicious")
    assert svc.get(acc.id).status == "blocked"
    svc.unblock(acc.id)
    assert svc.get(acc.id).status == "active"


def test_blocked_account_cannot_pay():
    svc = AccountService()
    acc = svc.register("sara@example.com")
    svc.block(acc.id, reason="x")
    with pytest.raises(AccountBlocked):
        svc.assert_can_pay(acc.id)