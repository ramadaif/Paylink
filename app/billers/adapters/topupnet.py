from __future__ import annotations

from decimal import Decimal

import httpx

from .base import BillerPayResult, BillerResultStatus, BillInquiryResult


class TopUpNetAdapter:
    """TopUpNet adapter (REST/JSON, async).

    It replies ACCEPTED first. Final result comes later via callback.
    """

    biller_name = "topupnet"

    def __init__(self, base_url: str, timeout_seconds: float = 10.0, transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=self.timeout_seconds, transport=self.transport)

    def inquire(self, account_ref: str) -> BillInquiryResult:
        with self._client() as client:
            response = client.get(f"/topups/{account_ref}")
            response.raise_for_status()
            data = response.json()
        return BillInquiryResult(
            account_ref=str(data.get("phone_number", account_ref)),
            amount_due=Decimal(str(data["amount_due"])),
            currency=str(data.get("currency", "EGP")),
        )

    def pay(self, *, reference: str, account_ref: str, amount: Decimal) -> BillerPayResult:
        payload = {
            "reference": reference,
            "phone_number": account_ref,
            "amount": str(Decimal(str(amount)).quantize(Decimal("0.01"))),
        }
        try:
            with self._client() as client:
                response = client.post("/payments", json=payload, headers={"Idempotency-Key": reference})
        except httpx.TimeoutException:
            return BillerPayResult(status=BillerResultStatus.TIMEOUT, reason="timeout")
        except httpx.HTTPError as exc:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason=str(exc))

        try:
            data = response.json()
        except ValueError:
            data = {"raw": response.text}

        status_value = str(data.get("status", "")).lower()
        provider_ref = data.get("provider_reference")
        provider_ref = str(provider_ref) if provider_ref else None

        # TopUpNet accepts first, then sends callback later.
        if response.status_code == 200 and status_value in {"accepted", "pending"}:
            return BillerPayResult(status=BillerResultStatus.ACCEPTED, provider_reference=provider_ref, raw=data)

        reason = str(data.get("reason") or data.get("error") or "refused")
        return BillerPayResult(status=BillerResultStatus.REFUSED, provider_reference=provider_ref, reason=reason, raw=data)

    def query_payment(self, *, reference: str) -> BillerPayResult:
        try:
            with self._client() as client:
                response = client.get(f"/payments/{reference}")
        except httpx.TimeoutException:
            return BillerPayResult(status=BillerResultStatus.TIMEOUT, reason="timeout")
        except httpx.HTTPError as exc:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason=str(exc))

        try:
            data = response.json()
        except ValueError:
            data = {"raw": response.text}

        status_value = str(data.get("status", "")).lower()
        if status_value in {"success", "paid", "confirmed"}:
            return BillerPayResult(status=BillerResultStatus.CONFIRMED, raw=data)
        if status_value in {"failed", "refused", "not_found"}:
            return BillerPayResult(status=BillerResultStatus.REFUSED, reason=str(data.get("reason", "failed")), raw=data)
        return BillerPayResult(status=BillerResultStatus.TIMEOUT, reason="unknown", raw=data)
