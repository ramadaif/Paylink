from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal

import httpx

from .base import BillerPayResult, BillerResultStatus, BillInquiryResult


def pounds_to_piasters(amount: Decimal) -> int:
    # v2 uses piasters (1 EGP = 100 piasters).
    return int((Decimal(str(amount)) * 100).quantize(Decimal(1)))


def piasters_to_pounds(amount_piasters: int) -> Decimal:
    return (Decimal(int(amount_piasters)) / Decimal(100)).quantize(Decimal("0.01"))


class ElectroCoV2Adapter:
    """ElectroCo v2 adapter.

    Change request (isolated here only):
    - field names changed (meter_code, amount_piasters, payment_ref, state/provider_ref)
    - amounts are in piasters
    - every request is signed
    """

    biller_name = "electroco"

    def __init__(self, base_url: str, timeout_seconds: float = 10.0, secret: str = "", transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.secret = secret
        self.transport = transport

    def _signature(self, method: str, path: str, body: str = "") -> str:
        message = f"{method.upper()}|{path}|{body}"
        return hmac.new(self.secret.encode(), message.encode(), hashlib.sha256).hexdigest()

    def _client(self) -> httpx.Client:
        transport = self.transport
        if transport is not None and not hasattr(transport, "handle_request"):
            from .electroco import _ASGITransportSyncAdapter

            transport = _ASGITransportSyncAdapter(transport)
        return httpx.Client(base_url=self.base_url, timeout=self.timeout_seconds, transport=transport)

    def inquire(self, account_ref: str) -> BillInquiryResult:
        path = f"/api/v2/invoices/{account_ref}"
        headers = {"X-ElectroCo-Signature": self._signature("GET", path, "")}
        with self._client() as client:
            response = client.get(path, headers=headers)
            response.raise_for_status()
            data = response.json()

        # v2: meter_code + amount_piasters
        return BillInquiryResult(
            account_ref=str(data.get("meter_code", account_ref)),
            amount_due=piasters_to_pounds(int(data["amount_piasters"])),
            currency=str(data.get("currency", "EGP")),
        )

    def pay(self, *, reference: str, account_ref: str, amount: Decimal) -> BillerPayResult:
        path = "/api/v2/payments"
        payload = {
            "payment_ref": reference,
            "meter_code": account_ref,
            "amount_piasters": pounds_to_piasters(amount),
        }
        body = json.dumps(payload, separators=(",", ":"))
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": reference,
            "X-ElectroCo-Signature": self._signature("POST", path, body),
        }
        try:
            with self._client() as client:
                response = client.post(path, content=body, headers=headers)
        except httpx.TimeoutException:
            return BillerPayResult(status=BillerResultStatus.TIMEOUT, reason="timeout")
        except httpx.HTTPError as exc:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason=str(exc))

        return self._read_response(response, reference)

    def query_payment(self, *, reference: str) -> BillerPayResult:
        path = f"/api/v2/payments/{reference}"
        headers = {"X-ElectroCo-Signature": self._signature("GET", path, "")}
        try:
            with self._client() as client:
                response = client.get(path, headers=headers)
        except httpx.TimeoutException:
            return BillerPayResult(status=BillerResultStatus.TIMEOUT, reason="timeout")
        except httpx.HTTPError as exc:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason=str(exc))
        return self._read_response(response, reference)

    def _read_response(self, response: httpx.Response, reference: str) -> BillerPayResult:
        try:
            data = response.json()
        except ValueError:
            data = {"raw": response.text}

        if response.status_code >= 500:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason="biller_error", raw=data)

        status_value = str(data.get("state", data.get("status", ""))).lower()
        provider_ref = data.get("provider_ref") or data.get("provider_reference")
        provider_ref = str(provider_ref) if provider_ref else None

        if response.status_code == 200 and status_value in {"paid", "confirmed", "success"}:
            return BillerPayResult(status=BillerResultStatus.CONFIRMED, provider_reference=provider_ref or reference, raw=data)

        if response.status_code == 200 and status_value in {"unknown", "pending", "processing"}:
            return BillerPayResult(status=BillerResultStatus.TIMEOUT, provider_reference=provider_ref, reason="unknown", raw=data)

        reason = str(data.get("reason") or data.get("error") or data.get("message") or "refused")
        return BillerPayResult(status=BillerResultStatus.REFUSED, provider_reference=provider_ref, reason=reason, raw=data)
