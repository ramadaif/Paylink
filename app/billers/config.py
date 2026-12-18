from __future__ import annotations

import os

from .factory import BillerConfig


def default_biller_configs() -> dict[str, BillerConfig]:
    timeout = float(os.getenv("BILLER_TIMEOUT_SECONDS", "10"))

    billers = {
        "electroco": os.getenv("ELECTROCO_BASE_URL", "http://electroco-mock:9001"),
        "topupnet": os.getenv("TOPUPNET_BASE_URL", "http://topupnet-mock:9002"),
        "aquaco": os.getenv("AQUACO_BASE_URL", "http://aquaco-mock:9003"),
    }

    return {
        name: BillerConfig(
            name=name,
            adapter=name,
            base_url=url,
            timeout_seconds=timeout,
        )
        for name, url in billers.items()
    }
