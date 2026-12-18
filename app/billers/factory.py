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

    def __init__(self, configs=None):
        self.configs = {}

        if configs:
            for config in configs.values():
                self.register(config)

    def register(self, config):
        self.configs[config.name.lower()] = config

    def for_biller(self, name):
        name = name.lower()

        if name not in self.configs:
            raise KeyError(f"No biller adapter configured for '{name}'")

        config = self.configs[name]

        if config.adapter == "electroco" or config.adapter == "electroco_v1":
            return ElectroCoAdapter(config.base_url, config.timeout_seconds)

        elif config.adapter == "electroco_v2":
            secret = config.options.get("secret", "") if config.options else ""
            return ElectroCoV2Adapter(
                config.base_url, config.timeout_seconds, secret
            )

        elif config.adapter == "topupnet" or config.adapter == "topupnet_async":
            return TopUpNetAdapter(config.base_url, config.timeout_seconds)

        elif config.adapter == "aquaco" or config.adapter == "aquaco_xml":
            return AquaCoAdapter(config.base_url, config.timeout_seconds)

        else:
            raise KeyError(f"Unknown adapter type '{config.adapter}' for biller '{name}'")
