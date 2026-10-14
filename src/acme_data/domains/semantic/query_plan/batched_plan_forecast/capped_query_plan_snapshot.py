"""Capped query plan snapshots: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.pending_entry_preference.lenient_cache_entry_preference import (
    LenientCacheEntryPreference,
    lenient_cache_entry_preference_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CappedQueryPlanSnapshotStatus(StrEnum):
    """Where a capped query plan snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedQueryPlanSnapshot:
    """The record of a capped query plan snapshot and its current status."""

    code: str
    name: str
    weight: float
    accuracy: float
    amount: float
    status: CappedQueryPlanSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryPlanSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryPlanSnapshotStatus) -> bool:
        match self.status:
            case CappedQueryPlanSnapshotStatus.NEW:
                return next_ == CappedQueryPlanSnapshotStatus.QUEUED
            case CappedQueryPlanSnapshotStatus.QUEUED:
                return next_ == CappedQueryPlanSnapshotStatus.FAILED
            case CappedQueryPlanSnapshotStatus.RUNNING:
                match next_:
                    case CappedQueryPlanSnapshotStatus.DONE:
                        return True
                return False
            case CappedQueryPlanSnapshotStatus.DONE:
                return next_ == CappedQueryPlanSnapshotStatus.FAILED
        return False

    def move_to(self, next_: CappedQueryPlanSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query plan snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.weight + self.amount, 2)

    def copy(self) -> CappedQueryPlanSnapshot:
        return CappedQueryPlanSnapshot(
            code=self.code,
            name=self.name,
            weight=self.weight,
            accuracy=self.accuracy,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_query_plan_snapshot(code: str, name: str) -> CappedQueryPlanSnapshot:
    """Starts a capped query plan snapshot in status new."""
    return CappedQueryPlanSnapshot(
        code=code,
        name=name,
        weight=0.0,
        accuracy=0.0,
        amount=0.0,
        status=CappedQueryPlanSnapshotStatus.NEW,
    )


class CappedQueryPlanSnapshotRule(Protocol):
    """A rule a capped query plan snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryPlanSnapshot) -> list[str]: ...


@dataclass
class CappedQueryPlanSnapshotAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CappedQueryPlanSnapshot) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class CappedQueryPlanSnapshotWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedQueryPlanSnapshot) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQueryPlanSnapshotAmountRangeRule:
    min: float
    max: float

    def check(self, item: CappedQueryPlanSnapshot) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQueryPlanSnapshotRequiredNameRule:
    message: str

    def check(self, item: CappedQueryPlanSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryPlanSnapshotAllowedNameRule:
    allowed: list[str]

    def check(self, item: CappedQueryPlanSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class CappedQueryPlanSnapshotNameLengthRule:
    max_length: int

    def check(self, item: CappedQueryPlanSnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryPlanSnapshotValidator:
    """Runs every rule of a capped query plan snapshot."""

    rules: list[CappedQueryPlanSnapshotRule]

    def validate(self, item: CappedQueryPlanSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedQueryPlanSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryPlanSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_plan_snapshot_validator() -> CappedQueryPlanSnapshotValidator:
    return CappedQueryPlanSnapshotValidator(
        rules=[CappedQueryPlanSnapshotAccuracyRangeRule(min=0.2, max=423.9), CappedQueryPlanSnapshotWeightRangeRule(min=2.2, max=1160.6), CappedQueryPlanSnapshotAmountRangeRule(min=7.4, max=781.1), CappedQueryPlanSnapshotRequiredNameRule(message="capped query plan snapshot needs a value"), CappedQueryPlanSnapshotAllowedNameRule(allowed=["adaptive"]), CappedQueryPlanSnapshotNameLengthRule(max_length=3600)],
    )


class CappedQueryPlanSnapshotFactor(Protocol):
    """One step of the capped query plan snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQueryPlanSnapshot, value: float) -> float: ...


@dataclass
class MinimumCappedQueryPlanSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedQueryPlanSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedQueryPlanSnapshotAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: CappedQueryPlanSnapshot, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class NameCappedQueryPlanSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedQueryPlanSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedQueryPlanSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedQueryPlanSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCappedQueryPlanSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedQueryPlanSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedQueryPlanSnapshotEngine:
    """Runs the capped query plan snapshot steps in order and keeps a trace of each."""

    steps: list[CappedQueryPlanSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedQueryPlanSnapshot) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedQueryPlanSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_query_plan_snapshot_engine() -> CappedQueryPlanSnapshotEngine:
    return CappedQueryPlanSnapshotEngine(
        steps=[MinimumCappedQueryPlanSnapshotAdjuster(minimum=7.2), CappedQueryPlanSnapshotAccuracyOffsetAdjuster(weight=1.77), NameCappedQueryPlanSnapshotAdjuster(factors={"retail": 1.1, "west": 0.82, "online": 0.97}), TieredCappedQueryPlanSnapshotAdjuster(bounds=[557.0, 6076.0, 8165.0], rates=[1.14, 1.06, 0.94]), CapCappedQueryPlanSnapshotAdjuster(cap=45791.0)],
        trace=[],
        floor=3.7,
        ceiling=36584.3,
    )


def capped_query_plan_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_capped_query_plan_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_query_plan_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def capped_query_plan_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_lenient_cache_entry_preferences_for_snapshot(
    items: list[LenientCacheEntryPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_query_plan_snapshots_from_preference(
    items: list[LenientCacheEntryPreference],
) -> list[CappedQueryPlanSnapshot]:
    out: list[CappedQueryPlanSnapshot] = []
    for item in items:
        derived = new_capped_query_plan_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_capped_query_plan_snapshot(item: CappedQueryPlanSnapshot) -> float:
    return lenient_cache_entry_preference_weight(9, True)
