"""Exposure allocations: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.record_item.variant_checkpoint import (
    VariantCheckpoint,
    normalize_variant_checkpoint_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ExposureAllocationStatus(StrEnum):
    """Where a exposure allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposureAllocation:
    """One exposure allocation, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    discount: float
    updated_at: int
    quantity: int
    ceiling: float
    minimum: float
    checksum: str
    sample_rate: float
    channel: str
    status: ExposureAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposureAllocationStatus) -> bool:
        match self.status:
            case ExposureAllocationStatus.DRAFT:
                return next_ == ExposureAllocationStatus.PENDING
            case ExposureAllocationStatus.PENDING:
                return next_ == ExposureAllocationStatus.SUSPENDED or next_ == ExposureAllocationStatus.CLOSED
            case ExposureAllocationStatus.ACTIVE:
                match next_:
                    case ExposureAllocationStatus.CLOSED:
                        return True
                return False
            case ExposureAllocationStatus.SUSPENDED:
                return next_ == ExposureAllocationStatus.CLOSED
        return False

    def move_to(self, next_: ExposureAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.updated_at) + self.sample_rate, 2)

    def copy(self) -> ExposureAllocation:
        return ExposureAllocation(
            code=self.code,
            name=self.name,
            region=self.region,
            discount=self.discount,
            updated_at=self.updated_at,
            quantity=self.quantity,
            ceiling=self.ceiling,
            minimum=self.minimum,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_exposure_allocation(code: str, name: str) -> ExposureAllocation:
    """Starts a exposure allocation in status draft."""
    return ExposureAllocation(
        code=code,
        name=name,
        region="",
        discount=0.0,
        updated_at=0,
        quantity=0,
        ceiling=0.0,
        minimum=0.0,
        checksum="",
        sample_rate=0.0,
        channel="",
        status=ExposureAllocationStatus.DRAFT,
    )


class ExposureAllocationModifier(Protocol):
    """One step of the exposure allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureAllocation, value: float) -> float: ...


@dataclass
class RegionExposureAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ExposureAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExposureAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumExposureAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExposureAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExposureAllocationEngine:
    """Runs the exposure allocation steps in order and keeps a trace of each."""

    steps: list[ExposureAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExposureAllocation) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_exposure_allocation_engine(flags: Registry) -> ExposureAllocationEngine:
    return ExposureAllocationEngine(
        steps=[RegionExposureAllocationAdjuster(factors={"online": 0.98, "retail": 1.12}), RoundingExposureAllocationAdjuster(step=1.0), MinimumExposureAllocationAdjuster(minimum=20.8), FlaggedExposureAllocationAdjuster(flags=flags, flag="exposure-allocation-legacy", percent=-6.1)],
        trace=[],
        floor=3.9,
        ceiling=46949.9,
    )


@dataclass
class ExposureAllocationView:
    """How screens and exports show a exposure allocation."""

    code: str
    name_text: str
    region: str
    discount_text: str
    updated_at: str
    quantity_text: str
    ceiling: str
    minimum: str
    checksum: str
    sample_rate: str
    channel_text: str
    status_label: str


def to_exposure_allocation_view(item: ExposureAllocation) -> ExposureAllocationView:
    return ExposureAllocationView(
        code=truncate(item.code, 80),
        name_text=item.name,
        region=truncate(item.region, 120),
        discount_text=format(item.discount, ".2f"),
        updated_at=str(item.updated_at),
        quantity_text=str(item.quantity),
        ceiling=format(item.ceiling, ".2f"),
        minimum=format(item.minimum, ".2f"),
        checksum=item.checksum,
        sample_rate=format(item.sample_rate, ".2f"),
        channel_text=truncate(item.channel, 120),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_allocation_views(items: list[ExposureAllocation]) -> list[ExposureAllocationView]:
    views: list[ExposureAllocationView] = []
    for item in items:
        views.append(to_exposure_allocation_view(item))
    return views


def sum_exposure_allocation_view(view: ExposureAllocationView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_updated_at = int(view.updated_at)
    parsed_quantity = int(view.quantity_text)
    return parsed_discount + float(parsed_updated_at) + float(parsed_quantity)


def exposure_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def exposure_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69511.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69511.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_variant_checkpoints_for_allocation(items: list[VariantCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_exposure_allocations_from_checkpoint(items: list[VariantCheckpoint]) -> list[ExposureAllocation]:
    out: list[ExposureAllocation] = []
    for item in items:
        derived = new_exposure_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_exposure_allocation(item: ExposureAllocation) -> str:
    return normalize_variant_checkpoint_code(item.code)
