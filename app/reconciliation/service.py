from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from app.payments.models import PaymentStatus
from app.payments.store import PaymentStore


@dataclass
class SettlementRecord:
    reference: str
    status: str  # e.g. paid/confirmed
    amount: Decimal | None = None


@dataclass
class ReconciliationDifference:
    reference: str
    kind: str
    details: str
    paylink_status: str | None = None
    settlement_status: str | None = None


@dataclass
class ReconciliationReport:
    biller_name: str
    business_date: str
    total_settlement_records: int
    matched: int
    differences: list[ReconciliationDifference] = field(default_factory=list)
    resolved: list[dict] = field(default_factory=list)


class ReconciliationError(ValueError):
    pass


def _normalize_status(value: str) -> str:
    v = value.strip().lower()
    if v in {"paid", "confirmed", "success", "completed"}:
        return "paid"
    if v in {"failed", "refused", "not_found"}:
        return "failed"
    return v


def parse_settlement_records(raw_records: list[dict]) -> list[SettlementRecord]:
    """Validate and parse settlement records. Raises ReconciliationError on bad input."""
    if not isinstance(raw_records, list):
        raise ReconciliationError("settlement file must contain a list of records")

    records: list[SettlementRecord] = []
    seen: set[str] = set()
    for i, item in enumerate(raw_records):
        if not isinstance(item, dict):
            raise ReconciliationError(f"record {i} is not an object")
        reference = item.get("reference")
        status = item.get("status")
        if not isinstance(reference, str) or not reference.strip():
            raise ReconciliationError(f"record {i} is missing reference")
        if not isinstance(status, str) or not status.strip():
            raise ReconciliationError(f"record {i} is missing status")
        if reference in seen:
            raise ReconciliationError(f"duplicate reference in settlement file: {reference}")
        seen.add(reference)

        amount = None
        if item.get("amount") is not None:
            try:
                amount = Decimal(str(item["amount"]))
            except Exception as exc:
                raise ReconciliationError(f"record {i} has invalid amount") from exc

        records.append(SettlementRecord(reference=reference.strip(), status=_normalize_status(status), amount=amount))

    return records


def run_reconciliation(
    *,
    store: PaymentStore,
    biller_name: str,
    business_date: str,
    raw_records: list[dict],
) -> ReconciliationReport:
    """Compare PayLink payments with a biller settlement file (US-26).

    Important: invalid file raises ReconciliationError and makes no changes.
    """
    # Validate first (no changes if invalid).
    records = parse_settlement_records(raw_records)
    settlement_by_ref = {r.reference: r for r in records}

    payments = [p for p in store.list_payments() if p.biller_name.lower() == biller_name.lower()]
    paylink_by_ref = {p.reference: p for p in payments}

    differences: list[ReconciliationDifference] = []
    resolved: list[dict] = []
    matched = 0

    # Check settlement records against PayLink.
    for ref, rec in settlement_by_ref.items():
        payment = paylink_by_ref.get(ref)
        if payment is None:
            differences.append(
                ReconciliationDifference(
                    reference=ref,
                    kind="SETTLEMENT_ONLY",
                    details="Settlement has a payment reference not found in PayLink.",
                    paylink_status=None,
                    settlement_status=rec.status,
                )
            )
            continue

        if payment.status == PaymentStatus.COMPLETED and rec.status == "paid":
            matched += 1
            continue

        # Hard case 7 / US-26 scenario 2: biller says paid but PayLink marked Failed.
        if payment.status == PaymentStatus.FAILED and rec.status == "paid":
            differences.append(
                ReconciliationDifference(
                    reference=ref,
                    kind="BILLER_PAID_BUT_PAYLINK_FAILED",
                    details="Biller settlement shows paid, but PayLink marked the payment as Failed. Flagged for support review.",
                    paylink_status=payment.status.value,
                    settlement_status=rec.status,
                )
            )
            continue

        # US-26 scenario 4: Unknown resolved by settlement file.
        if payment.status == PaymentStatus.UNKNOWN and rec.status == "paid":
            store.mark_completed(ref, cause="reconciliation: settlement confirms payment received", provider_reference=payment.provider_reference)
            resolved.append({"reference": ref, "action": "UNKNOWN_TO_COMPLETED", "reason": "present in settlement file"})
            continue

        if payment.status == PaymentStatus.UNKNOWN and rec.status != "paid":
            store.mark_failed(ref, cause="reconciliation: settlement shows payment not received", reason="not_in_settlement_as_paid")
            store.mark_refunded(ref, cause="hold released after reconciliation confirmed non-receipt")
            resolved.append({"reference": ref, "action": "UNKNOWN_TO_FAILED_REFUNDED", "reason": "not confirmed as paid in settlement file"})
            continue

        # Any other mismatch.
        differences.append(
            ReconciliationDifference(
                reference=ref,
                kind="STATUS_MISMATCH",
                details="Settlement and PayLink statuses do not match.",
                paylink_status=payment.status.value,
                settlement_status=rec.status,
            )
        )

    # Check PayLink completed payments missing from settlement.
    for ref, payment in paylink_by_ref.items():
        if payment.status == PaymentStatus.COMPLETED and ref not in settlement_by_ref:
            differences.append(
                ReconciliationDifference(
                    reference=ref,
                    kind="PAYLINK_COMPLETED_MISSING_AT_BILLER",
                    details="PayLink has a Completed payment that is missing from the settlement file.",
                    paylink_status=payment.status.value,
                    settlement_status=None,
                )
            )

        # Unknown missing from file entirely (US-26 scenario 4).
        if payment.status == PaymentStatus.UNKNOWN and ref not in settlement_by_ref:
            store.mark_failed(ref, cause="reconciliation: payment missing from settlement file", reason="missing_from_settlement")
            store.mark_refunded(ref, cause="hold released after reconciliation confirmed non-receipt")
            resolved.append({"reference": ref, "action": "UNKNOWN_TO_FAILED_REFUNDED", "reason": "missing from settlement file"})

    return ReconciliationReport(
        biller_name=biller_name,
        business_date=business_date,
        total_settlement_records=len(records),
        matched=matched,
        differences=differences,
        resolved=resolved,
    )
