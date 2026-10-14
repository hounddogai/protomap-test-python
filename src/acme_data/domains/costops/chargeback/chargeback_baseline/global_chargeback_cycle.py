"""Global chargeback cycles: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalChargebackCycleStatus(StrEnum):
    """Where a global chargeback cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalChargebackCycle:
    """A global chargeback cycle. Its code is unique within a tenant."""

    code: str
    name: str
    channel: str
    label: str
    unit: str
    tags: list[str]
    category: str
    summary: str
    quantity: int
    status: GlobalChargebackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalChargebackCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalChargebackCycleStatus) -> bool:
        match self.status:
            case GlobalChargebackCycleStatus.DRAFT:
                return next_ == GlobalChargebackCycleStatus.SUSPENDED
            case GlobalChargebackCycleStatus.PENDING:
                match next_:
                    case GlobalChargebackCycleStatus.SUSPENDED:
                        return True
                return False
            case GlobalChargebackCycleStatus.ACTIVE:
                return next_ == GlobalChargebackCycleStatus.SUSPENDED or next_ == GlobalChargebackCycleStatus.CLOSED
            case GlobalChargebackCycleStatus.SUSPENDED:
                return next_ == GlobalChargebackCycleStatus.CLOSED
        return False

    def move_to(self, next_: GlobalChargebackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global chargeback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> GlobalChargebackCycle:
        return GlobalChargebackCycle(
            code=self.code,
            name=self.name,
            channel=self.channel,
            label=self.label,
            unit=self.unit,
            tags=self.tags,
            category=self.category,
            summary=self.summary,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_chargeback_cycle(code: str, name: str) -> GlobalChargebackCycle:
    """Starts a global chargeback cycle in status draft."""
    return GlobalChargebackCycle(
        code=code,
        name=name,
        channel="",
        label="",
        unit="",
        tags=[],
        category="",
        summary="",
        quantity=0,
        status=GlobalChargebackCycleStatus.DRAFT,
    )


class GlobalChargebackCycleAdjuster(Protocol):
    """One step of the global chargeback cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalChargebackCycle, value: float) -> float: ...


@dataclass
class TieredGlobalChargebackCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalChargebackCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalChargebackCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalChargebackCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelGlobalChargebackCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalChargebackCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalChargebackCycleQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: GlobalChargebackCycle, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentGlobalChargebackCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalChargebackCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalChargebackCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalChargebackCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalChargebackCycleEngine:
    """Runs the global chargeback cycle steps in order and keeps a trace of each."""

    steps: list[GlobalChargebackCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalChargebackCycle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalChargebackCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_chargeback_cycle_engine(flags: Registry) -> GlobalChargebackCycleEngine:
    return GlobalChargebackCycleEngine(
        steps=[TieredGlobalChargebackCycleAdjuster(bounds=[1089.0, 7128.0, 7953.0, 9939.0], rates=[1.16, 0.97, 0.81, 0.85]), RoundingGlobalChargebackCycleAdjuster(step=5.0), ChannelGlobalChargebackCycleAdjuster(factors={"east": 0.76, "central": 1.1, "retail": 1.29}), GlobalChargebackCycleQuantityOffsetAdjuster(weight=0.34), PercentGlobalChargebackCycleAdjuster(percent=-7.0), FlaggedGlobalChargebackCycleAdjuster(flags=flags, flag="global-chargeback-cycle-rolling", percent=-2.0)],
        trace=[],
        floor=4.8,
        ceiling=61889.6,
    )


@dataclass
class GlobalChargebackCycleView:
    """How screens and exports show a global chargeback cycle."""

    code: str
    name: str
    channel_text: str
    label: str
    unit_text: str
    category: str
    summary: str
    quantity: str
    status_label: str


def to_global_chargeback_cycle_view(item: GlobalChargebackCycle) -> GlobalChargebackCycleView:
    return GlobalChargebackCycleView(
        code=item.code,
        name=truncate(item.name, 80),
        channel_text=truncate(item.channel, 64),
        label=item.label,
        unit_text=truncate(item.unit, 40),
        category=item.category,
        summary=item.summary,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_global_chargeback_cycle_views(items: list[GlobalChargebackCycle]) -> list[GlobalChargebackCycleView]:
    views: list[GlobalChargebackCycleView] = []
    for item in items:
        views.append(to_global_chargeback_cycle_view(item))
    return views


def sum_global_chargeback_cycle_view(view: GlobalChargebackCycleView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def global_chargeback_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4419.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4419.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_global_chargeback_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_chargeback_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
