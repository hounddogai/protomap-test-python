"""Weighted query plan variances: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedQueryPlanVarianceStatus(StrEnum):
    """Where a weighted query plan variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedQueryPlanVariance:
    """The record of a weighted query plan variance and its current status."""

    code: str
    label: str
    window_days: int
    checksum: str
    bytes_scanned: int
    quantity: int
    title: str
    status: WeightedQueryPlanVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQueryPlanVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedQueryPlanVarianceStatus) -> bool:
        match self.status:
            case WeightedQueryPlanVarianceStatus.OPEN:
                return next_ == WeightedQueryPlanVarianceStatus.RESOLVED or next_ == WeightedQueryPlanVarianceStatus.REOPENED
            case WeightedQueryPlanVarianceStatus.IN_REVIEW:
                match next_:
                    case WeightedQueryPlanVarianceStatus.REOPENED | WeightedQueryPlanVarianceStatus.ARCHIVED:
                        return True
                return False
            case WeightedQueryPlanVarianceStatus.RESOLVED:
                match next_:
                    case WeightedQueryPlanVarianceStatus.REOPENED | WeightedQueryPlanVarianceStatus.ARCHIVED:
                        return True
                return False
            case WeightedQueryPlanVarianceStatus.REOPENED:
                match next_:
                    case WeightedQueryPlanVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedQueryPlanVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted query plan variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted query plan variance'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.quantity) - float(self.bytes_scanned), 2)

    def copy(self) -> WeightedQueryPlanVariance:
        return WeightedQueryPlanVariance(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            checksum=self.checksum,
            bytes_scanned=self.bytes_scanned,
            quantity=self.quantity,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_query_plan_variance(code: str, label: str) -> WeightedQueryPlanVariance:
    """Starts a weighted query plan variance in status open."""
    return WeightedQueryPlanVariance(
        code=code,
        label=label,
        window_days=0,
        checksum="",
        bytes_scanned=0,
        quantity=0,
        title="",
        status=WeightedQueryPlanVarianceStatus.OPEN,
    )


class WeightedQueryPlanVarianceRule(Protocol):
    """A rule a weighted query plan variance must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQueryPlanVariance) -> list[str]: ...


@dataclass
class WeightedQueryPlanVarianceChecksumLengthRule:
    max_length: int

    def check(self, item: WeightedQueryPlanVariance) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQueryPlanVarianceCodePrefixRule:
    prefix: str

    def check(self, item: WeightedQueryPlanVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedQueryPlanVarianceRequiredCodeRule:
    message: str

    def check(self, item: WeightedQueryPlanVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryPlanVarianceValidator:
    """Runs every rule of a weighted query plan variance."""

    rules: list[WeightedQueryPlanVarianceRule]

    def validate(self, item: WeightedQueryPlanVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedQueryPlanVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQueryPlanVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_query_plan_variance_validator() -> WeightedQueryPlanVarianceValidator:
    return WeightedQueryPlanVarianceValidator(
        rules=[WeightedQueryPlanVarianceChecksumLengthRule(max_length=1000), WeightedQueryPlanVarianceCodePrefixRule(prefix="ACM"), WeightedQueryPlanVarianceRequiredCodeRule(message="weighted query plan variance needs an entry")],
    )


class WeightedQueryPlanVarianceStore(Protocol):
    """Keeps weighted query plan variances by code."""

    def find(self, code: str) -> WeightedQueryPlanVariance | None: ...

    def save(self, item: WeightedQueryPlanVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQueryPlanVariance]: ...


@dataclass
class MemoryWeightedQueryPlanVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQueryPlanVariance]
    order: list[str]

    def find(self, code: str) -> WeightedQueryPlanVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQueryPlanVariance) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[WeightedQueryPlanVariance]:
        out: list[WeightedQueryPlanVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_query_plan_variance_store() -> WeightedQueryPlanVarianceStore:
    return MemoryWeightedQueryPlanVarianceStore(items={}, order=[])


@dataclass
class CachedWeightedQueryPlanVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQueryPlanVarianceStore
    entries: dict[str, WeightedQueryPlanVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQueryPlanVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQueryPlanVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQueryPlanVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQueryPlanVariance]:
        return self.inner.list()


def new_cached_weighted_query_plan_variance_store(
    inner: MemoryWeightedQueryPlanVarianceStore,
    ttl: int,
    clock: Clock,
) -> WeightedQueryPlanVarianceStore:
    return CachedWeightedQueryPlanVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQueryPlanVarianceQuery:
    """Selects weighted query plan variances. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQueryPlanVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQueryPlanVariance]) -> list[WeightedQueryPlanVariance]:
        matched: list[WeightedQueryPlanVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_query_plan_variances(
    store: WeightedQueryPlanVarianceStore,
    query: WeightedQueryPlanVarianceQuery,
) -> list[WeightedQueryPlanVariance]:
    return query.apply(store.list())


class WeightedQueryPlanVarianceStep(Protocol):
    """One step of the weighted query plan variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedQueryPlanVariance, value: float) -> float: ...


@dataclass
class CapWeightedQueryPlanVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedQueryPlanVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelWeightedQueryPlanVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedQueryPlanVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedQueryPlanVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedQueryPlanVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedQueryPlanVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedQueryPlanVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedQueryPlanVarianceQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedQueryPlanVariance, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedWeightedQueryPlanVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedQueryPlanVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedQueryPlanVarianceEngine:
    """Runs the weighted query plan variance steps in order and keeps a trace of each."""

    steps: list[WeightedQueryPlanVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedQueryPlanVariance) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedQueryPlanVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_query_plan_variance_engine(flags: Registry) -> WeightedQueryPlanVarianceEngine:
    return WeightedQueryPlanVarianceEngine(
        steps=[CapWeightedQueryPlanVarianceAdjuster(cap=46595.0), LabelWeightedQueryPlanVarianceAdjuster(factors={"west": 0.96, "east": 1.17, "retail": 1.1}), RoundingWeightedQueryPlanVarianceAdjuster(step=0.1), MinimumWeightedQueryPlanVarianceAdjuster(minimum=20.5), WeightedQueryPlanVarianceQuantityOffsetAdjuster(weight=0.81), FlaggedWeightedQueryPlanVarianceAdjuster(flags=flags, flag="weighted-query-plan-variance-weighted", percent=-3.6)],
        trace=[],
        floor=0.1,
        ceiling=44599.4,
    )


@dataclass
class WeightedQueryPlanVarianceView:
    """How screens and exports show a weighted query plan variance."""

    code: str
    label: str
    window_days_text: str
    checksum: str
    bytes_scanned: str
    quantity_text: str
    title_text: str
    status_label: str


def to_weighted_query_plan_variance_view(item: WeightedQueryPlanVariance) -> WeightedQueryPlanVarianceView:
    return WeightedQueryPlanVarianceView(
        code=truncate(item.code, 120),
        label=item.label,
        window_days_text=str(item.window_days),
        checksum=item.checksum,
        bytes_scanned=str(item.bytes_scanned),
        quantity_text=str(item.quantity),
        title_text=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_query_plan_variance_views(
    items: list[WeightedQueryPlanVariance],
) -> list[WeightedQueryPlanVarianceView]:
    views: list[WeightedQueryPlanVarianceView] = []
    for item in items:
        views.append(to_weighted_query_plan_variance_view(item))
    return views


def sum_weighted_query_plan_variance_view(view: WeightedQueryPlanVarianceView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_window_days) + float(parsed_bytes_scanned) + float(parsed_quantity)


@dataclass
class WeightedQueryPlanVarianceReport:
    """Totals of weighted query plan variances by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_query_plan_variance_report(
    title: str,
    items: list[WeightedQueryPlanVariance],
    clock: Clock,
) -> WeightedQueryPlanVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedQueryPlanVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_query_plan_variance(score: float) -> str:
    """Names the band a weighted query plan variance score falls in."""
    if score < 1.6:
        return "ok"
    if score < 22.3:
        return "minimal"
    if score < 58.2:
        return "low"
    if score < 78.7:
        return "high"
    return "elevated"


def weighted_query_plan_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52587.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52587.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_query_plan_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_query_plan_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
