from __future__ import annotations

import os

from .factory import BillerConfig


def default_biller_configs() -> dict[str, BillerConfig]:
    """Biller registry: adding a biller that speaks an existing protocol needs
    one entry here and nothing else (NFR-7 / hard case 8).

    URLs and timeout come from the environment so the same image runs locally
    and in docker compose without code changes.
    """
    timeout = float(os.getenv("BILLER_TIMEOUT_SECONDS", "10"))
    return {
        "electroco": BillerConfig(
            name="electroco",
            adapter="electroco",
            base_url=os.getenv("ELECTROCO_BASE_URL", "http://electroco-mock:9001"),
            timeout_seconds=timeout,
        ),
        "topupnet": BillerConfig(
            name="topupnet",
            adapter="topupnet",
            base_url=os.getenv("TOPUPNET_BASE_URL", "http://topupnet-mock:9002"),
            timeout_seconds=timeout,
        ),
        "aquaco": BillerConfig(
            name="aquaco",
            adapter="aquaco",
            base_url=os.getenv("AQUACO_BASE_URL", "http://aquaco-mock:9003"),
            timeout_seconds=timeout,
        ),
    }
