from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.fees import router as fees_router
from app.fees.service import calculate_fee
from app.fraud.config import FraudConfigStore, InvalidConfigValue
from app.payments.wallet_service import (
    PAID,
    REFUSED,
    TIMEOUT,
    BillerResult,
    IdempotencyConflict,
    PaymentService,
    RefundNotAllowed,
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

    def query(self, reference: str) -> dict:
        # A real biller adapter replaces this with a real status lookup (FR-13).
        return {"status": "NO_ANSWER"}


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
        self.audit = fees_router.get_audit()
        self.accounts = AccountService(self.audit)
        self.wallets = WalletService(self.audit)
        self.config = FraudConfigStore(self.audit)
        self.notifier = LogNotifier()
        self.payments = PaymentService(
            self.accounts,
            self.wallets,
            StubBiller(),
            self.notifier,
            audit=self.audit,
            config_store=self.config,
        )
        self.wallet_of: dict[int, int] = {}  # account_id -> wallet_id


_container = Container()


def get_container() -> Container:
    return _container


def reset_container() -> None:
    global _container
    fees_router.reset_audit()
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


def require_role(*allowed: str):
    """Simple role check placeholder until the real auth module is wired in."""
    def dependency(x_user_role: str = Header(default="customer", alias="X-User-Role")) -> None:
        if x_user_role.strip().lower() not in allowed:
            raise HTTPException(
                status_code=403, detail=f"Requires role: {'/'.join(allowed)}"
            )

    return dependency


require_admin = require_role("admin")
require_support = require_role("support", "admin")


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


@router.post(
    "/accounts/{account_id}/verify",
    tags=["accounts"],
    dependencies=[Depends(require_admin)],
)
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
    # The fee is always calculated server-side from biller_id and amount.
    agent_id: int | None = None
    agent_wallet_id: int | None = None


@router.post("/payments", tags=["payments"])
def create_payment(body: PayIn, idempotency_key: str = Header(...)):
    c = get_container()
    _account(c, body.account_id)
    try:
        fee = calculate_fee(body.biller_id, body.amount)
    except KeyError as exc:
        raise HTTPException(
            status_code=400, detail=f"Unknown biller '{body.biller_id}'"
        ) from exc
    try:
        payment = c.payments.pay(
            account_id=body.account_id,
            wallet_id=c.wallet_of[body.account_id],
            idempotency_key=idempotency_key,
            biller_id=body.biller_id,
            amount=body.amount,
            fee=fee,
            agent_id=body.agent_id,
            agent_wallet_id=body.agent_wallet_id,
        )
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _payment_json(payment)


# Kept on /wallet-payments so it does not shadow GET /payments/{reference}
# from app/payments/router.py (the /payments/pay-bill flow).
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


@router.get(
    "/support/payments/{reference}",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def support_search_payment(reference: str):
    return get_payment(reference)


class ReasonIn(BaseModel):
    reason: str


class AttemptIn(BaseModel):
    attempt_no: int = Field(ge=1, le=3)


@router.post(
    "/support/payments/{payment_id}/confirm",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def support_confirm(payment_id: str):
    c = get_container()
    try:
        return _payment_json(c.payments.confirm(payment_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="Payment not found")


@router.post(
    "/support/payments/{payment_id}/refuse",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def support_refuse(payment_id: str, body: ReasonIn):
    c = get_container()
    try:
        return _payment_json(c.payments.refuse(payment_id, body.reason))
    except KeyError:
        raise HTTPException(status_code=404, detail="Payment not found")


@router.post(
    "/support/payments/{payment_id}/requery",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def support_requery(payment_id: str, body: AttemptIn):
    c = get_container()
    try:
        return _payment_json(c.payments.requery(payment_id, body.attempt_no))
    except KeyError:
        raise HTTPException(status_code=404, detail="Payment not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/support/accounts/{account_id}/block",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def support_block(account_id: int, body: BlockIn):
    c = get_container()
    _account(c, account_id)
    c.accounts.block(account_id, body.reason, actor="support")
    return _account_json(c, c.accounts.get(account_id))


@router.post(
    "/support/accounts/{account_id}/unblock",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def support_unblock(account_id: int):
    c = get_container()
    _account(c, account_id)
    c.accounts.unblock(account_id, actor="support")
    return _account_json(c, c.accounts.get(account_id))


@router.get(
    "/support/audit",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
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


# ---------------- Refunds (FR-27) ----------------
class RefundRequestIn(BaseModel):
    payment_id: str
    reason: str


def _refund_json(request) -> dict:
    return {
        "payment_id": request.payment_id,
        "reason": request.reason,
        "requested_by": request.requested_by,
        "status": request.status,
        "created_at": request.created_at.isoformat() if request.created_at else None,
        "decided_by": request.decided_by,
        "decision_reason": request.decision_reason,
    }


@router.post("/refund-requests", status_code=201, tags=["refunds"])
def request_refund(body: RefundRequestIn):
    c = get_container()
    try:
        return _refund_json(
            c.payments.request_refund(body.payment_id, body.reason, requested_by="customer")
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="Payment not found")
    except RefundNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/support/refund-requests/{payment_id}/approve",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def approve_refund(payment_id: str):
    c = get_container()
    try:
        return _refund_json(c.payments.approve_refund(payment_id, actor="support"))
    except KeyError:
        raise HTTPException(status_code=404, detail="Refund request not found")
    except RefundNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/support/refund-requests/{payment_id}/reject",
    tags=["support"],
    dependencies=[Depends(require_support)],
)
def reject_refund(payment_id: str, body: ReasonIn):
    c = get_container()
    try:
        return _refund_json(
            c.payments.reject_refund(payment_id, actor="support", reason=body.reason)
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="Refund request not found")
    except RefundNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# ---------------- Runtime fraud configuration (FR-24) ----------------
class FraudConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_payment: Decimal | None = None
    max_payment: Decimal | None = None
    daily_limit_basic: Decimal | None = None
    daily_limit_verified: Decimal | None = None
    velocity_max_payments: int | None = None
    velocity_window_seconds: int | None = None
    velocity_block_minutes: int | None = None


@router.get(
    "/admin/fraud-config",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)
def get_fraud_config():
    c = get_container()
    return {k: str(v) for k, v in c.config.get().as_dict().items()}


@router.put(
    "/admin/fraud-config",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)
def update_fraud_config(body: FraudConfigIn):
    c = get_container()
    try:
        config = c.config.update("admin", **body.model_dump(exclude_none=True))
    except InvalidConfigValue as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {k: str(v) for k, v in config.as_dict().items()}
