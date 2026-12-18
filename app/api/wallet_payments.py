from decimal import Decimal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.audit.log import AuditLog
from app.payments.wallet_service import (
    PAID,
    REFUSED,
    TIMEOUT,
    BillerResult,
    PaymentService,
)
from app.wallet.accounts import AccountService
from app.wallet.service import WalletService


class StubBiller:
    """بديل مؤقت لحد ما زميلك يوصّل الـ adapters الحقيقية (ElectroCo وAquaCo وTopUpNet)."""

    def pay(self, biller_id: str, reference: str, amount: Decimal) -> BillerResult:
        if biller_id == "aquaco":
            return BillerResult(REFUSED, "INVALID_ACCOUNT")
        if biller_id == "slowco":
            return BillerResult(TIMEOUT)
        return BillerResult(PAID)


class LogNotifier:
    """بديل مؤقت للـ Notifications module."""

    def __init__(self):
        self.messages: list[dict] = []

    def payment_completed(self, account_id: int, payment_id: str) -> None:
        self.messages.append(
            {"account_id": account_id, "type": "COMPLETED", "payment_id": payment_id}
        )

    def payment_failed(self, account_id: int, reason: str) -> None:
        self.messages.append({"account_id": account_id, "type": "FAILED", "reason": reason})


class Container:
    """المكان الوحيد اللي بنوصّل فيه الـ modules ببعض."""

    def __init__(self):
        self.audit = AuditLog()
        self.accounts = AccountService(self.audit)
        self.wallets = WalletService(self.audit)
        self.notifier = LogNotifier()
        self.payments = PaymentService(
            self.accounts, self.wallets, StubBiller(), self.notifier
        )
        self.wallet_of: dict[int, int] = {}  # account_id -> wallet_id


_container = Container()


def get_container() -> Container:
    return _container


def reset_container() -> None:
    global _container
    _container = Container()


def money(value: Decimal) -> str:
    # الفلوس بتتبعت كـ string علشان مفيش float أبدًا
    return f"{value:.2f}"


def _account(c: Container, account_id: int):
    try:
        return c.accounts.get(account_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Account not found")


def _account_json(c: Container, acc) -> dict:
    return {
        "id": acc.id,
        "email": acc.email,
        "type": acc.type,
        "verification_level": acc.verification_level,
        "status": acc.status,
        "wallet_id": c.wallet_of.get(acc.id),
    }


def _payment_json(p) -> dict:
    return {
        "id": p.id,
        "account_id": p.account_id,
        "amount": money(p.amount),
        "state": p.state_name,
        "reason": p.reason,
        "agent_id": p.agent_id,
        "commission": (
            money(p.commission_amount) if p.commission_amount is not None else None
        ),
        "history": [
            {"from_state": h.from_state, "event": h.event, "to_state": h.to_state}
            for h in p.history
        ],
    }


router = APIRouter()


# ---------------- Accounts ----------------
class RegisterIn(BaseModel):
    email: str
    type: str = "customer"  # customer / agent


@router.post("/accounts", status_code=201, tags=["accounts"])
def register(body: RegisterIn):
    c = get_container()
    acc = c.accounts.register(body.email, body.type)
    c.wallet_of[acc.id] = c.wallets.create_wallet(acc.id)
    return _account_json(c, acc)


@router.post("/accounts/{account_id}/verify", tags=["accounts"])
def verify(account_id: int):
    c = get_container()
    _account(c, account_id)
    c.accounts.verify(account_id, actor="admin")
    return _account_json(c, c.accounts.get(account_id))


# ---------------- Wallet ----------------
class TopUpIn(BaseModel):
    amount: Decimal = Field(gt=0)


@router.get("/wallets/{account_id}", tags=["wallet"])
def wallet_balance(account_id: int):
    c = get_container()
    _account(c, account_id)
    w = c.wallet_of[account_id]
    return {"available": money(c.wallets.available(w)), "held": money(c.wallets.held(w))}


@router.post("/wallets/{account_id}/topup", tags=["wallet"])
def top_up(account_id: int, body: TopUpIn):
    c = get_container()
    _account(c, account_id)
    w = c.wallet_of[account_id]
    c.wallets.top_up(w, body.amount, actor=f"account:{account_id}", reason="wallet top-up")
    return {"available": money(c.wallets.available(w)), "held": money(c.wallets.held(w))}


@router.get("/wallets/{account_id}/transactions", tags=["wallet"])
def wallet_transactions(account_id: int):
    c = get_container()
    _account(c, account_id)
    w = c.wallet_of[account_id]
    return [
        {
            "type": e.type,
            "available_delta": money(e.available_delta),
            "held_delta": money(e.held_delta),
            "payment_id": e.payment_id,
        }
        for e in c.wallets.entries(w)
    ]


# ---------------- Payments ----------------
class PayIn(BaseModel):
    account_id: int
    biller_id: str
    amount: Decimal = Field(gt=0)
    fee: Decimal = Field(default=Decimal("0.00"), ge=0)  # زميلك (Fees) هيحسبها بعدين
    agent_id: int | None = None
    agent_wallet_id: int | None = None


@router.post("/payments", tags=["payments"])
def create_payment(body: PayIn, idempotency_key: str = Header(...)):
    c = get_container()
    _account(c, body.account_id)
    payment = c.payments.pay(
        account_id=body.account_id,
        wallet_id=c.wallet_of[body.account_id],
        idempotency_key=idempotency_key,
        biller_id=body.biller_id,
        amount=body.amount,
        fee=body.fee,
        agent_id=body.agent_id,
        agent_wallet_id=body.agent_wallet_id,
    )
    return _payment_json(payment)


@router.get("/wallet-payments/{payment_id}", tags=["payments"])
def get_payment(payment_id: str):
    c = get_container()
    try:
        return _payment_json(c.payments.get(payment_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="Payment not found")


# ---------------- Support ----------------
class BlockIn(BaseModel):
    reason: str


@router.get("/support/payments/{reference}", tags=["support"])
def support_search_payment(reference: str):
    return get_payment(reference)


@router.post("/support/accounts/{account_id}/block", tags=["support"])
def support_block(account_id: int, body: BlockIn):
    c = get_container()
    _account(c, account_id)
    c.accounts.block(account_id, body.reason, actor="support")
    return _account_json(c, c.accounts.get(account_id))


@router.post("/support/accounts/{account_id}/unblock", tags=["support"])
def support_unblock(account_id: int):
    c = get_container()
    _account(c, account_id)
    c.accounts.unblock(account_id, actor="support")
    return _account_json(c, c.accounts.get(account_id))


@router.get("/support/audit", tags=["support"])
def support_audit(action: str | None = None):
    c = get_container()
    return [
        {
            "id": r.id,
            "at": r.at.isoformat(),
            "actor": r.actor,
            "action": r.action,
            "reason": r.reason,
            "details": r.details,
        }
        for r in c.audit.records(action)
    ]