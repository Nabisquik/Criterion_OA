"""Pipeline registry. Supporting a new pipeline = one adapter module + one line here."""

from __future__ import annotations

from criterion_pipeline.adapters.alatenn import AlaTennAdapter
from criterion_pipeline.adapters.base import Adapter
from criterion_pipeline.adapters.tallgrass import TallgrassAdapter

REGISTRY: dict[str, type[Adapter]] = {
    AlaTennAdapter.spec.key: AlaTennAdapter,
    TallgrassAdapter.spec.key: TallgrassAdapter,
}

__all__ = ["REGISTRY", "Adapter"]
