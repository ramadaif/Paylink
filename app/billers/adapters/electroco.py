from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import httpx

from .base import BillerPayResult, BillerResultStatus, BillInquiryResult


class ElectroCoAdapter:
    """ElectroCo adapter (REST/JSON). Confirms payments immediately."""

    biller_name = "electroco"

    def __init__(self, base_url: str, timeout_seconds: float = 10.0, transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _client(self) -> httpx.Client:
        transport = self.transport
        # httpx 0.29 ASGITransport is async-only; wrap it so sync tests can use it.
        if transport is not None and not hasattr(transport, "handle_request"):
            transport = _ASGITransportSyncAdapter(transport)
        return httpx.Client(base_url=self.base_url, timeout=self.timeout_seconds, transport=transport)

    def inquire(self, account_ref: str) -> BillInquiryResult:
        with self._client() as client:
            response = client.get(f"/bills/{account_ref}")
            response.raise_for_status()
            data = response.json()
        return BillInquiryResult(
            account_ref=str(data.get("meter_number", account_ref)),
            amount_due=Decimal(str(data["amount_due"])),
            currency=str(data.get("currency", "EGP")),
        )

    def pay(self, *, reference: str, account_ref: str, amount: Decimal) -> BillerPayResult:
        payload = {
            "reference": reference,
            "meter_number": account_ref,
            "amount": str(Decimal(str(amount)).quantize(Decimal("0.01"))),
        }
        try:
            with self._client() as client:
                response = client.post(
                    "/payments",
                    json=payload,
                    headers={"Idempotency-Key": reference},
                )
        except httpx.TimeoutException:
            # Timeout => payment should become Unknown (money stays held).
            return BillerPayResult(status=BillerResultStatus.TIMEOUT, reason="timeout")
        except httpx.HTTPError as exc:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason=str(exc))

        return self._read_response(response, reference)

    def query_payment(self, *, reference: str) -> BillerPayResult:
        """Re-query payment result (used when payment is Unknown)."""
        try:
            with self._client() as client:
                response = client.get(f"/payments/{reference}")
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

        status_value = str(data.get("status", "")).lower()
        provider_ref = data.get("provider_reference")
        provider_ref = str(provider_ref) if provider_ref else None

        if response.status_code == 200 and status_value in {"paid", "confirmed", "success"}:
            return BillerPayResult(status=BillerResultStatus.CONFIRMED, provider_reference=provider_ref or reference, raw=data)

        if response.status_code == 200 and status_value in {"unknown", "pending", "processing"}:
            return BillerPayResult(status=BillerResultStatus.TIMEOUT, provider_reference=provider_ref, reason="unknown", raw=data)

        reason = str(data.get("reason") or data.get("error") or data.get("message") or "refused")
        return BillerPayResult(status=BillerResultStatus.REFUSED, provider_reference=provider_ref, reason=reason, raw=data)


class _ASGITransportSyncAdapter:
    """Small helper so async-only ASGITransport works with sync httpx.Client in tests."""

    def __init__(self, transport: Any):
        self.transport = transport

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        async def run():
            response = await self.transport.handle_async_request(request)
            content = await response.aread()
            return httpx.Response(
                status_code=response.status_code,
                headers=response.headers,
                content=content,
                request=request,
                extensions=response.extensions,
            )

        return asyncio.run(run())
