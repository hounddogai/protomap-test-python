"""Pending cache entry notices: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingCacheEntryNoticeStatus(StrEnum):
    """Where a pending cache entry notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingCacheEntryNotice:
    """A pending cache entry notice. Its code is unique within a tenant."""

    code: str
    label: str
    region: str
    country: str
    discount: float
    status: PendingCacheEntryNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntryNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntryNoticeStatus) -> bool:
        match self.status:
            case PendingCacheEntryNoticeStatus.NEW:
                match next_:
                    case PendingCacheEntryNoticeStatus.QUEUED | PendingCacheEntryNoticeStatus.FAILED:
                        return True
                return False
            case PendingCacheEntryNoticeStatus.QUEUED:
                match next_:
                    case PendingCacheEntryNoticeStatus.DONE:
                        return True
                return False
            case PendingCacheEntryNoticeStatus.RUNNING:
                return next_ == PendingCacheEntryNoticeStatus.FAILED
            case PendingCacheEntryNoticeStatus.DONE:
                return next_ == PendingCacheEntryNoticeStatus.FAILED
        return False

    def move_to(self, next_: PendingCacheEntryNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending cache entry notice'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> PendingCacheEntryNotice:
        return PendingCacheEntryNotice(
            code=self.code,
            label=self.label,
            region=self.region,
            country=self.country,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_cache_entry_notice(code: str, label: str) -> PendingCacheEntryNotice:
    """Starts a pending cache entry notice in status new."""
    return PendingCacheEntryNotice(
        code=code,
        label=label,
        region="",
        country="",
        discount=0.0,
        status=PendingCacheEntryNoticeStatus.NEW,
    )


class PendingCacheEntryNoticeRule(Protocol):
    """A rule a pending cache entry notice must pass. Check returns its problems, or none."""

    def check(self, item: PendingCacheEntryNotice) -> list[str]: ...


@dataclass
class PendingCacheEntryNoticeRequiredRegionRule:
    message: str

    def check(self, item: PendingCacheEntryNotice) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryNoticeCountryLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntryNotice) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntryNoticeRequiredCodeRule:
    message: str

    def check(self, item: PendingCacheEntryNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryNoticeValidator:
    """Runs every rule of a pending cache entry notice."""

    rules: list[PendingCacheEntryNoticeRule]

    def validate(self, item: PendingCacheEntryNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCacheEntryNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCacheEntryNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cache_entry_notice_validator() -> PendingCacheEntryNoticeValidator:
    return PendingCacheEntryNoticeValidator(
        rules=[PendingCacheEntryNoticeRequiredRegionRule(message="pending cache entry notice needs a value"), PendingCacheEntryNoticeCountryLengthRule(max_length=80), PendingCacheEntryNoticeRequiredCodeRule(message="pending cache entry notice needs a value")],
    )


class PendingCacheEntryNoticeStep(Protocol):
    """One step of the pending cache entry notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCacheEntryNotice, value: float) -> float: ...


@dataclass
class RoundingPendingCacheEntryNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingCacheEntryNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionPendingCacheEntryNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PendingCacheEntryNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingCacheEntryNoticeDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: PendingCacheEntryNotice, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class TieredPendingCacheEntryNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCacheEntryNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingCacheEntryNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingCacheEntryNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingCacheEntryNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingCacheEntryNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingCacheEntryNoticeEngine:
    """Runs the pending cache entry notice steps in order and keeps a trace of each."""

    steps: list[PendingCacheEntryNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingCacheEntryNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingCacheEntryNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_cache_entry_notice_engine() -> PendingCacheEntryNoticeEngine:
    return PendingCacheEntryNoticeEngine(
        steps=[RoundingPendingCacheEntryNoticeAdjuster(step=5.0), RegionPendingCacheEntryNoticeAdjuster(factors={"online": 0.71, "south": 1.26}), PendingCacheEntryNoticeDiscountOffsetAdjuster(weight=0.61), TieredPendingCacheEntryNoticeAdjuster(bounds=[1550.0, 6469.0, 6557.0, 6793.0], rates=[1.11, 1.1, 1.04, 1.1]), PercentPendingCacheEntryNoticeAdjuster(percent=-14.4), MinimumPendingCacheEntryNoticeAdjuster(minimum=39.2)],
        trace=[],
        floor=0.8,
        ceiling=28147.6,
    )


@dataclass
class PendingCacheEntryNoticeView:
    """How screens and exports show a pending cache entry notice."""

    code: str
    label: str
    region_text: str
    country: str
    discount_text: str
    status_label: str


def to_pending_cache_entry_notice_view(item: PendingCacheEntryNotice) -> PendingCacheEntryNoticeView:
    return PendingCacheEntryNoticeView(
        code=item.code,
        label=item.label,
        region_text=item.region,
        country=item.country,
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_cache_entry_notice_views(items: list[PendingCacheEntryNotice]) -> list[PendingCacheEntryNoticeView]:
    views: list[PendingCacheEntryNoticeView] = []
    for item in items:
        views.append(to_pending_cache_entry_notice_view(item))
    return views


def sum_pending_cache_entry_notice_view(view: PendingCacheEntryNoticeView) -> float:
    parsed_discount = float(view.discount_text)
    return parsed_discount


@dataclass
class PendingCacheEntryNoticeReport:
    """Totals of pending cache entry notices by region."""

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


def build_pending_cache_entry_notice_report(
    title: str,
    items: list[PendingCacheEntryNotice],
    clock: Clock,
) -> PendingCacheEntryNoticeReport:
    groups: dict[str, list[PendingCacheEntryNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingCacheEntryNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingCacheEntryNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_pending_cache_entry_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_cache_entry_notice(score: float) -> str:
    """Names the band a pending cache entry notice score falls in."""
    if score < 54.2:
        return "high"
    if score < 83.7:
        return "critical"
    return "medium"


def probe_pending_cache_entry_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-cache-entry-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_cache_entry_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61380.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61380.0:
            break
        spent += amount
        accepted += 1
    return accepted
