"""Regional domain baselines: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalDomainBaselineStatus(StrEnum):
    """Where a regional domain baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalDomainBaseline:
    """The record of a regional domain baseline and its current status."""

    code: str
    label: str
    region: str
    model_id: str
    version: int
    notes: str
    limit: int
    partition: str
    capacity: int
    expires_at: int
    status: RegionalDomainBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDomainBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalDomainBaselineStatus) -> bool:
        match self.status:
            case RegionalDomainBaselineStatus.REQUESTED:
                return next_ == RegionalDomainBaselineStatus.GRANTED or next_ == RegionalDomainBaselineStatus.EXPIRED
            case RegionalDomainBaselineStatus.GRANTED:
                return next_ == RegionalDomainBaselineStatus.REVOKED
            case RegionalDomainBaselineStatus.REVOKED:
                return next_ == RegionalDomainBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalDomainBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional domain baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'regional domain baseline'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.capacity) * float(self.expires_at), 2)

    def copy(self) -> RegionalDomainBaseline:
        return RegionalDomainBaseline(
            code=self.code,
            label=self.label,
            region=self.region,
            model_id=self.model_id,
            version=self.version,
            notes=self.notes,
            limit=self.limit,
            partition=self.partition,
            capacity=self.capacity,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_domain_baseline(code: str, label: str) -> RegionalDomainBaseline:
    """Starts a regional domain baseline in status requested."""
    return RegionalDomainBaseline(
        code=code,
        label=label,
        region="",
        model_id="",
        version=0,
        notes="",
        limit=0,
        partition="",
        capacity=0,
        expires_at=0,
        status=RegionalDomainBaselineStatus.REQUESTED,
    )


class RegionalDomainBaselineRule(Protocol):
    """A rule a regional domain baseline must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDomainBaseline) -> list[str]: ...


@dataclass
class RegionalDomainBaselineModelIdLengthRule:
    max_length: int

    def check(self, item: RegionalDomainBaseline) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainBaselineRegionLengthRule:
    max_length: int

    def check(self, item: RegionalDomainBaseline) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainBaselineCodeLengthRule:
    max_length: int

    def check(self, item: RegionalDomainBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainBaselineExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalDomainBaseline) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDomainBaselineValidator:
    """Runs every rule of a regional domain baseline."""

    rules: list[RegionalDomainBaselineRule]

    def validate(self, item: RegionalDomainBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalDomainBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDomainBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_domain_baseline_validator() -> RegionalDomainBaselineValidator:
    return RegionalDomainBaselineValidator(
        rules=[RegionalDomainBaselineModelIdLengthRule(max_length=86400), RegionalDomainBaselineRegionLengthRule(max_length=80), RegionalDomainBaselineCodeLengthRule(max_length=1000), RegionalDomainBaselineExpiresAtRangeRule(min=16, max=255)],
    )


class RegionalDomainBaselineFactor(Protocol):
    """One step of the regional domain baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDomainBaseline, value: float) -> float: ...


@dataclass
class CapRegionalDomainBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalDomainBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalDomainBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalDomainBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalDomainBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalDomainBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalDomainBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalDomainBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionRegionalDomainBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RegionalDomainBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalDomainBaselineLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: RegionalDomainBaseline, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RegionalDomainBaselineEngine:
    """Runs the regional domain baseline steps in order and keeps a trace of each."""

    steps: list[RegionalDomainBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalDomainBaseline) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalDomainBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_domain_baseline_engine(flags: Registry) -> RegionalDomainBaselineEngine:
    return RegionalDomainBaselineEngine(
        steps=[CapRegionalDomainBaselineAdjuster(cap=41274.0), FlaggedRegionalDomainBaselineAdjuster(flags=flags, flag="regional-domain-baseline-adaptive", percent=3.7), MinimumRegionalDomainBaselineAdjuster(minimum=24.8), TieredRegionalDomainBaselineAdjuster(bounds=[1863.0, 8207.0], rates=[0.98, 1.13]), RegionRegionalDomainBaselineAdjuster(factors={"online": 0.83, "north": 0.93}), RegionalDomainBaselineLimitOffsetAdjuster(weight=1.02)],
        trace=[],
        floor=1.6,
        ceiling=93878.6,
    )


@dataclass
class RegionalDomainBaselineView:
    """How screens and exports show a regional domain baseline."""

    code: str
    label_text: str
    region: str
    model_id: str
    version: str
    notes: str
    limit_text: str
    partition: str
    capacity_text: str
    expires_at: str
    status_label: str


def to_regional_domain_baseline_view(item: RegionalDomainBaseline) -> RegionalDomainBaselineView:
    return RegionalDomainBaselineView(
        code=item.code,
        label_text=truncate(item.label, 80),
        region=item.region,
        model_id=item.model_id,
        version=str(item.version),
        notes=truncate(item.notes, 120),
        limit_text=str(item.limit),
        partition=item.partition,
        capacity_text=str(item.capacity),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_domain_baseline_views(items: list[RegionalDomainBaseline]) -> list[RegionalDomainBaselineView]:
    views: list[RegionalDomainBaselineView] = []
    for item in items:
        views.append(to_regional_domain_baseline_view(item))
    return views


def sum_regional_domain_baseline_view(view: RegionalDomainBaselineView) -> float:
    parsed_version = int(view.version)
    parsed_limit = int(view.limit_text)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_version) + float(parsed_limit) + float(parsed_capacity)


@dataclass
class RegionalDomainBaselineReport:
    """Totals of regional domain baselines by region."""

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


def build_regional_domain_baseline_report(
    title: str,
    items: list[RegionalDomainBaseline],
    clock: Clock,
) -> RegionalDomainBaselineReport:
    groups: dict[str, list[RegionalDomainBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalDomainBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return RegionalDomainBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_domain_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def regional_domain_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46275.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46275.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_domain_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
