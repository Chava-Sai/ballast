"""Versioned shadow billing.

Free-tier calls cost $0, but every call is billed against list prices so the unit economics
(cost per answer, per tenant, per prompt version) are known before a paid tier is needed.
Each ledger row records which price-table version produced its cost.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.telemetry.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class ModelPrice:
    input: float
    output: float
    cached_input: float | None = None


class PriceBook:
    def __init__(self, config: dict[str, Any]) -> None:
        self.current: str = str(config["current"])
        self.versions: dict[str, dict[str, ModelPrice]] = {}
        self.sources: dict[str, str] = {}
        for version, spec in config["versions"].items():
            self.sources[str(version)] = spec.get("source", "")
            self.versions[str(version)] = {
                model: ModelPrice(
                    input=float(p["input"]),
                    output=float(p["output"]),
                    cached_input=float(p["cached_input"]) if "cached_input" in p else None,
                )
                for model, p in spec["models"].items()
            }
        if self.current not in self.versions:
            raise ValueError(f"current price version {self.current} not defined")
        self._warned: set[str] = set()

    def price(self, model: str, version: str | None = None) -> ModelPrice | None:
        return self.versions[version or self.current].get(model)

    def cost(
        self, model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0, version: str | None = None
    ) -> tuple[float, str]:
        version = version or self.current
        price = self.price(model, version)
        if price is None:
            if model not in self._warned:
                log.warning("price_missing", model=model, version=version)
                self._warned.add(model)
            return 0.0, version
        cached = min(max(cached_tokens, 0), input_tokens)
        cached_rate = price.cached_input if price.cached_input is not None else price.input
        usd = ((input_tokens - cached) * price.input + cached * cached_rate + output_tokens * price.output) / 1e6
        return round(usd, 10), version
