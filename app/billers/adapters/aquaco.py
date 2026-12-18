from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import httpx

from .base import BillerPayResult, BillerResultStatus, BillInquiryResult

# AquaCo ResultCode -> PayLink refusal reason
_REFUSAL_REASONS = {
    "12": "amount above the bill",
    "21": "unknown bill",
    "22": "invalid amount",
    "24": "not_found",
}


class AquaCoAdapter:
    """AquaCo adapter (SOAP-style XML over HTTP).

    AquaCo uses different field names (BillNumber, PaidAmount, TxnRef) and
    numeric result codes. This adapter converts them to PayLink's own format.
    """

    biller_name = "aquaco"

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _client(self) -> httpx.Client:
        transport = self.transport
        # httpx 0.29 ASGITransport is async-only; wrap it so sync tests can use it.
        if transport is not None and not hasattr(transport, "handle_request"):
            transport = _ASGITransportSyncAdapter(transport)
        return httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_seconds,
            transport=transport,
        )

    def inquire(self, account_ref: str) -> BillInquiryResult:
        body = (
            "<Envelope><Body><InquireWaterBill>"
            f"<BillNumber>{account_ref}</BillNumber>"
            "</InquireWaterBill></Body></Envelope>"
        )
        with self._client() as client:
            response = client.post("/inquiry", content=body)
        root = ET.fromstring(response.text)

        code = root.findtext(".//ResultCode")
        if code not in (None, "0"):
            raise ValueError(_REFUSAL_REASONS.get(code, "inquiry failed"))

        return BillInquiryResult(
            account_ref=root.findtext(".//BillNumber") or account_ref,
            amount_due=Decimal(root.findtext(".//AmountDue")),
            currency=root.findtext(".//Currency") or "EGP",
        )

    def pay(
        self, *, reference: str, account_ref: str, amount: Decimal
    ) -> BillerPayResult:
        body = (
            "<Envelope><Body><PayWaterBill>"
            f"<Reference>{reference}</Reference>"
            f"<BillNumber>{account_ref}</BillNumber>"
            f"<PaidAmount>{Decimal(str(amount)).quantize(Decimal('0.01'))}</PaidAmount>"
            "</PayWaterBill></Body></Envelope>"
        )
        try:
            with self._client() as client:
                response = client.post("/payments", content=body)
        except httpx.TimeoutException:
            # Timeout => payment should become Unknown (money stays held).
            return BillerPayResult(
                status=BillerResultStatus.TIMEOUT, reason="timeout"
            )
        except httpx.HTTPError as exc:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason=str(exc))

        return self._read_response(response, reference)

    def query_payment(self, *, reference: str) -> BillerPayResult:
        """Re-query an AquaCo payment (used when a payment is Unknown)."""
        try:
            with self._client() as client:
                response = client.get(f"/payments/{reference}")
        except httpx.TimeoutException:
            return BillerPayResult(
                status=BillerResultStatus.TIMEOUT, reason="timeout"
            )
        except httpx.HTTPError as exc:
            return BillerPayResult(status=BillerResultStatus.ERROR, reason=str(exc))

        return self._read_response(response, reference)

    def _read_response(
        self, response: httpx.Response, reference: str
    ) -> BillerPayResult:
        root = ET.fromstring(response.text)
        code = root.findtext(".//ResultCode") or ""
        provider_ref = root.findtext(".//TxnRef") or None
        raw = {"xml": response.text}

        if response.status_code >= 500 or code in {"98", "99"}:
            return BillerPayResult(
                status=BillerResultStatus.ERROR, reason="biller_error", raw=raw
            )

        if code == "0":
            return BillerPayResult(
                status=BillerResultStatus.CONFIRMED,
                provider_reference=provider_ref or reference,
                raw=raw,
            )

        if code in _REFUSAL_REASONS:
            return BillerPayResult(
                status=BillerResultStatus.REFUSED,
                provider_reference=provider_ref,
                reason=_REFUSAL_REASONS[code],
                raw=raw,
            )

        return BillerPayResult(
            status=BillerResultStatus.ERROR, reason="unknown_result", raw=raw
        )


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
