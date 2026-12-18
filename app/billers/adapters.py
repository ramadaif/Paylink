from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal

import httpx


def _money_str(amount: Decimal) -> str:
    return str(Decimal(str(amount)).quantize(Decimal("0.01")))


class ElectroCoAdapter:
    """ElectroCo adapter.
    Change request applied: new field names, amounts in piasters, signed requests.
    """

    def __init__(self, base_url: str, timeout: float = 10.0, secret: str = "dev-secret", transport=None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.secret = secret
        self.transport = transport

    def _client(self):
        return httpx.Client(timeout=self.timeout, transport=self.transport)

    def _piasters(self, amount: Decimal) -> int:
        # pounds -> piasters
        return int((Decimal(str(amount)) * 100).quantize(Decimal(1)))

    def _sign(self, method: str, path: str, body: str) -> str:
        message = f"{method.upper()}|{path}|{body}".encode()
        return hmac.new(self.secret.encode(), message, hashlib.sha256).hexdigest()

    def pay(self, reference: str, account_ref: str, amount: Decimal) -> dict:
        path = "/api/v2/payments"
        payload = {
            "payment_ref": reference,
            "meter_code": account_ref,
            "amount_piasters": self._piasters(amount),
        }
        body = json.dumps(payload, separators=(",", ":"))
        headers = {
            "Content-Type": "application/json",
            "X-Signature": self._sign("POST", path, body),
            "Idempotency-Key": reference,
        }
        try:
            with self._client() as client:
                r = client.post(self.base_url + path, content=body, headers=headers)
            data = r.json()
        except httpx.TimeoutException:
            return {"status": "TIMEOUT"}
        except (httpx.HTTPError, ValueError):
            return {"status": "ERROR", "reason": "http_error"}

        state = str(data.get("state", "")).lower()
        if state in ("paid", "confirmed", "success"):
            return {"status": "CONFIRMED", "provider_reference": data.get("provider_ref", reference)}
        return {"status": "REFUSED", "reason": data.get("reason", "refused")}

    def query(self, reference: str) -> dict:
        path = f"/api/v2/payments/{reference}"
        headers = {"X-Signature": self._sign("GET", path, "")}
        try:
            with self._client() as client:
                r = client.get(self.base_url + path, headers=headers)
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return {"status": "NO_ANSWER"}

        state = str(data.get("state", "")).lower()
        if state in ("paid", "confirmed", "success"):
            return {"status": "CONFIRMED"}
        if state in ("refused", "failed", "not_found"):
            return {"status": "REFUSED"}
        return {"status": "NO_ANSWER"}


class TopUpNetAdapter:
    """TopUpNet (async): accepts then callback later."""

    def __init__(self, base_url: str, timeout: float = 10.0, transport=None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport

    def _client(self):
        return httpx.Client(timeout=self.timeout, transport=self.transport)

    def pay(self, reference: str, account_ref: str, amount: Decimal) -> dict:
        payload = {"reference": reference, "phone_number": account_ref, "amount": _money_str(amount)}
        try:
            with self._client() as client:
                r = client.post(self.base_url + "/payments", json=payload)
            try:
                data = r.json()
            except ValueError:
                data = {"raw": r.text}
        except httpx.TimeoutException:
            return {"status": "TIMEOUT"}
        except httpx.HTTPError:
            return {"status": "ERROR", "reason": "http_error"}

        # check HTTP status codes (5xx -> ERROR, 4xx -> REFUSED)
        if r.status_code >= 500:
            return {"status": "ERROR", "reason": data.get("reason", "server_error")}
        if r.status_code >= 400:
            return {"status": "REFUSED", "reason": data.get("reason", "refused")}

        status = str(data.get("status", "")).lower()
        if status in ("accepted", "pending"):
            return {"status": "ACCEPTED", "provider_reference": data.get("provider_reference")}
        return {"status": "REFUSED", "reason": data.get("reason", "refused")}

    def query(self, reference: str) -> dict:
        return {"status": "NO_ANSWER"}


def get_biller_adapter(
    biller_name: str,
    *,
    electroco_url: str,
    topupnet_url: str,
    timeout: float,
    electroco_secret: str = "dev-secret",
    transport=None,
):
    """Simple factory: choose adapter by biller name."""
    name = biller_name.lower()
    if name == "electroco":
        return ElectroCoAdapter(electroco_url, timeout, secret=electroco_secret, transport=transport)
    if name == "topupnet":
        return TopUpNetAdapter(topupnet_url, timeout, transport=transport)
    raise ValueError("unknown biller")
