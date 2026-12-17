from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .adapters.aquaco import AquaCoAdapter
from .adapters.base import BillerAdapter
from .adapters.electroco import ElectroCoAdapter
from .adapters.electroco_v2 import ElectroCoV2Adapter
from .adapters.topupnet import TopUpNetAdapter


@dataclass(frozen=True)
class BillerConfig:
    name: str
    adapter: str
    base_url: str
    timeout_seconds: float = 10.0
    options: dict[str, Any] | None = None


class BillerAdapterFactory:
    """Returns the right adapter for a biller name."""

    def __init__(self, configs: dict[str, BillerConfig] | None = None):
        self._configs: dict[str, BillerConfig] = {}
        for cfg in (configs or {}).values():
            self.register(cfg)

    def register(self, config: BillerConfig) -> None:
        self._configs[config.name.lower()] = config

    def for_biller(self, name: str) -> BillerAdapter:
        key = name.lower()
        if key not in self._configs:
            raise KeyError(f"No biller adapter configured for '{name}'")

        cfg = self._configs[key]
        adapter = cfg.adapter.lower()
        options = cfg.options or {}

        if adapter in {"electroco", "electroco_v1"}:
            return ElectroCoAdapter(base_url=cfg.base_url, timeout_seconds=cfg.timeout_seconds)

        if adapter in {"electroco_v2"}:
            secret = str(options.get("secret", ""))
            return ElectroCoV2Adapter(base_url=cfg.base_url, timeout_seconds=cfg.timeout_seconds, secret=secret)

        if adapter in {"topupnet", "topupnet_async"}:
            return TopUpNetAdapter(base_url=cfg.base_url, timeout_seconds=cfg.timeout_seconds)
        if adapter in {"aquaco", "aquaco_xml"}:
            return AquaCoAdapter(base_url=cfg.base_url, timeout_seconds=cfg.timeout_seconds)

        raise KeyError(f"Unknown adapter type '{cfg.adapter}' for biller '{name}'")
