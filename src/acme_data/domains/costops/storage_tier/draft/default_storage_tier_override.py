"""Default storage tier overrides: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultStorageTierOverrideStatus(StrEnum):
    """Where a default storage tier override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultStorageTierOverride:
    """The record of a default storage tier override and its current status."""

    code: str
    name: str
    partition: str
    region: str
    locale: str
    title: str
    reviewer: str
    cost: float
    notes: str
    status: DefaultStorageTierOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStorageTierOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultStorageTierOverrideStatus) -> bool:
        match self.status:
            case DefaultStorageTierOverrideStatus.REQUESTED:
                return next_ == DefaultStorageTierOverrideStatus.GRANTED
            case DefaultStorageTierOverrideStatus.GRANTED:
                return next_ == DefaultStorageTierOverrideStatus.REVOKED or next_ == DefaultStorageTierOverrideStatus.EXPIRED
            case DefaultStorageTierOverrideStatus.REVOKED:
                return next_ == DefaultStorageTierOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultStorageTierOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default storage tier override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default storage tier override'} {self.code}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> DefaultStorageTierOverride:
        return DefaultStorageTierOverride(
            code=self.code,
            name=self.name,
            partition=self.partition,
            region=self.region,
            locale=self.locale,
            title=self.title,
            reviewer=self.reviewer,
            cost=self.cost,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_storage_tier_override(code: str, name: str) -> DefaultStorageTierOverride:
    """Starts a default storage tier override in status requested."""
    return DefaultStorageTierOverride(
        code=code,
        name=name,
        partition="",
        region="",
        locale="",
        title="",
        reviewer="",
        cost=0.0,
        notes="",
        status=DefaultStorageTierOverrideStatus.REQUESTED,
    )


class DefaultStorageTierOverrideRule(Protocol):
    """A rule a default storage tier override must pass. Check returns its problems, or none."""

    def check(self, item: DefaultStorageTierOverride) -> list[str]: ...


@dataclass
class DefaultStorageTierOverrideRequiredCodeRule:
    message: str

    def check(self, item: DefaultStorageTierOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStorageTierOverrideRequiredRegionRule:
    message: str

    def check(self, item: DefaultStorageTierOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStorageTierOverrideRequiredPartitionRule:
    message: str

    def check(self, item: DefaultStorageTierOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStorageTierOverrideCostRangeRule:
    min: float
    max: float

    def check(self, item: DefaultStorageTierOverride) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class DefaultStorageTierOverrideRequiredNameRule:
    message: str

    def check(self, item: DefaultStorageTierOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStorageTierOverrideRegionLengthRule:
    max_length: int

    def check(self, item: DefaultStorageTierOverride) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStorageTierOverrideValidator:
    """Runs every rule of a default storage tier override."""

    rules: list[DefaultStorageTierOverrideRule]

    def validate(self, item: DefaultStorageTierOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultStorageTierOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultStorageTierOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_storage_tier_override_validator() -> DefaultStorageTierOverrideValidator:
    return DefaultStorageTierOverrideValidator(
        rules=[DefaultStorageTierOverrideRequiredCodeRule(message="default storage tier override needs a value"), DefaultStorageTierOverrideRequiredRegionRule(message="default storage tier override needs an entry"), DefaultStorageTierOverrideRequiredPartitionRule(message="default storage tier override needs this field"), DefaultStorageTierOverrideCostRangeRule(min=5.7, max=899.8), DefaultStorageTierOverrideRequiredNameRule(message="default storage tier override needs an entry"), DefaultStorageTierOverrideRegionLengthRule(max_length=64)],
    )


class DefaultStorageTierOverrideModifier(Protocol):
    """One step of the default storage tier override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultStorageTierOverride, value: float) -> float: ...


@dataclass
class DefaultStorageTierOverrideCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: DefaultStorageTierOverride, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CapDefaultStorageTierOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultStorageTierOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultStorageTierOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultStorageTierOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultStorageTierOverrideEngine:
    """Runs the default storage tier override steps in order and keeps a trace of each."""

    steps: list[DefaultStorageTierOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultStorageTierOverride) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultStorageTierOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_storage_tier_override_engine() -> DefaultStorageTierOverrideEngine:
    return DefaultStorageTierOverrideEngine(
        steps=[DefaultStorageTierOverrideCostOffsetAdjuster(weight=1.64), CapDefaultStorageTierOverrideAdjuster(cap=26600.0), RoundingDefaultStorageTierOverrideAdjuster(step=0.5)],
        trace=[],
        floor=1.3,
        ceiling=25372.8,
    )


@dataclass
class DefaultStorageTierOverrideReport:
    """Totals of default storage tier overrides by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_default_storage_tier_override_report(
    title: str,
    items: list[DefaultStorageTierOverride],
    clock: Clock,
) -> DefaultStorageTierOverrideReport:
    groups: dict[str, list[DefaultStorageTierOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultStorageTierOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultStorageTierOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_storage_tier_override_code(code: str) -> str:
    """Puts a default storage tier override code in its canonical DSTO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSTO-"):
        return clean
    return f"DSTO-{clean.replace(' ', '-')}"


def probe_default_storage_tier_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-storage-tier-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_storage_tier_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
