"""Legacy retention allocations: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyRetentionAllocationStatus(StrEnum):
    """Where a legacy retention allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyRetentionAllocation:
    """A legacy retention allocation as the retention team keeps it."""

    code: str
    label: str
    dataset_id: str
    model_id: str
    reviewer: str
    visible: bool
    starts_at: int
    attributes: dict[str, str]
    notes: str
    status: LegacyRetentionAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRetentionAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyRetentionAllocationStatus) -> bool:
        match self.status:
            case LegacyRetentionAllocationStatus.CREATED:
                match next_:
                    case LegacyRetentionAllocationStatus.RETIRED:
                        return True
                return False
            case LegacyRetentionAllocationStatus.VALIDATED:
                return next_ == LegacyRetentionAllocationStatus.PUBLISHED or next_ == LegacyRetentionAllocationStatus.RETIRED
            case LegacyRetentionAllocationStatus.PUBLISHED:
                match next_:
                    case LegacyRetentionAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyRetentionAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy retention allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> LegacyRetentionAllocation:
        return LegacyRetentionAllocation(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            model_id=self.model_id,
            reviewer=self.reviewer,
            visible=self.visible,
            starts_at=self.starts_at,
            attributes=self.attributes,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_retention_allocation(code: str, label: str) -> LegacyRetentionAllocation:
    """Starts a legacy retention allocation in status created."""
    return LegacyRetentionAllocation(
        code=code,
        label=label,
        dataset_id="",
        model_id="",
        reviewer="",
        visible=False,
        starts_at=0,
        attributes={},
        notes="",
        status=LegacyRetentionAllocationStatus.CREATED,
    )


class LegacyRetentionAllocationModifier(Protocol):
    """One step of the legacy retention allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyRetentionAllocation, value: float) -> float: ...


@dataclass
class MinimumLegacyRetentionAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyRetentionAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLegacyRetentionAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyRetentionAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyRetentionAllocationStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: LegacyRetentionAllocation, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class FlaggedLegacyRetentionAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyRetentionAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyRetentionAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyRetentionAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyRetentionAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyRetentionAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyRetentionAllocationEngine:
    """Runs the legacy retention allocation steps in order and keeps a trace of each."""

    steps: list[LegacyRetentionAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyRetentionAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyRetentionAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_retention_allocation_engine(flags: Registry) -> LegacyRetentionAllocationEngine:
    return LegacyRetentionAllocationEngine(
        steps=[MinimumLegacyRetentionAllocationAdjuster(minimum=38.5), TieredLegacyRetentionAllocationAdjuster(bounds=[2968.0, 3464.0, 5019.0], rates=[0.95, 1.02, 0.92]), LegacyRetentionAllocationStartsAtOffsetAdjuster(weight=1.48), FlaggedLegacyRetentionAllocationAdjuster(flags=flags, flag="legacy-retention-allocation-lenient", percent=-4.0), RoundingLegacyRetentionAllocationAdjuster(step=1.0), CapLegacyRetentionAllocationAdjuster(cap=38267.0)],
        trace=[],
        floor=3.9,
        ceiling=92854.3,
    )


@dataclass
class LegacyRetentionAllocationView:
    """How screens and exports show a legacy retention allocation."""

    code: str
    label: str
    dataset_id: str
    model_id_text: str
    reviewer: str
    visible_text: str
    starts_at_text: str
    notes_text: str
    status_label: str


def to_legacy_retention_allocation_view(item: LegacyRetentionAllocation) -> LegacyRetentionAllocationView:
    return LegacyRetentionAllocationView(
        code=item.code,
        label=truncate(item.label, 40),
        dataset_id=truncate(item.dataset_id, 120),
        model_id_text=truncate(item.model_id, 40),
        reviewer=item.reviewer,
        visible_text=f"{item.visible}",
        starts_at_text=str(item.starts_at),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_retention_allocation_views(
    items: list[LegacyRetentionAllocation],
) -> list[LegacyRetentionAllocationView]:
    views: list[LegacyRetentionAllocationView] = []
    for item in items:
        views.append(to_legacy_retention_allocation_view(item))
    return views


def sum_legacy_retention_allocation_view(view: LegacyRetentionAllocationView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_starts_at)


def legacy_retention_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39346.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39346.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_retention_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
