def payment_completed(reference: str) -> str:
    return f"Your payment {reference} was completed successfully."


def payment_failed(reference: str, reason: str) -> str:
    return f"Your payment {reference} failed. Reason: {reason}"


def build_message(reference: str, status: str, reason: str = "") -> str:
    if status == "Completed":
        return payment_completed(reference)
    return payment_failed(reference, reason)