"""Storage tier mappings: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StorageTierMappingStatus(StrEnum):
    """Where a storage tier mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StorageTierMapping:
    """A storage tier mapping as the storage tier team keeps it."""

    code: str
    label: str
    checksum: str
    score: float
    budget: float
    description: str
    status: StorageTierMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StorageTierMappingStatus) -> bool:
        match self.status:
            case StorageTierMappingStatus.PROPOSED:
                return next_ == StorageTierMappingStatus.REJECTED
            case StorageTierMappingStatus.APPROVED:
                match next_:
                    case StorageTierMappingStatus.REJECTED | StorageTierMappingStatus.WITHDRAWN:
                        return True
                return False
            case StorageTierMappingStatus.REJECTED:
                match next_:
                    case StorageTierMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(self.budget - self.score, 2)

    def copy(self) -> StorageTierMapping:
        return StorageTierMapping(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            score=self.score,
            budget=self.budget,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_mapping(code: str, label: str) -> StorageTierMapping:
    """Starts a storage tier mapping in status proposed."""
    return StorageTierMapping(
        code=code,
        label=label,
        checksum="",
        score=0.0,
        budget=0.0,
        description="",
        status=StorageTierMappingStatus.PROPOSED,
    )


class StorageTierMappingFactor(Protocol):
    """One step of the storage tier mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierMapping, value: float) -> float: ...


@dataclass
class MinimumStorageTierMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStorageTierMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelStorageTierMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StorageTierMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStorageTierMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierMappingEngine:
    """Runs the storage tier mapping steps in order and keeps a trace of each."""

    steps: list[StorageTierMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StorageTierMapping) -> float:
        current = item.weighted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_storage_tier_mapping_engine(flags: Registry) -> StorageTierMappingEngine:
    return StorageTierMappingEngine(
        steps=[MinimumStorageTierMappingAdjuster(minimum=19.7), TieredStorageTierMappingAdjuster(bounds=[2214.0, 9660.0], rates=[1.09, 0.89]), LabelStorageTierMappingAdjuster(factors={"north": 1.18, "online": 1.07}), FlaggedStorageTierMappingAdjuster(flags=flags, flag="storage-tier-mapping-seasonal", percent=-9.7)],
        trace=[],
        floor=4.3,
        ceiling=45172.6,
    )


def storage_tier_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_storage_tier_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
