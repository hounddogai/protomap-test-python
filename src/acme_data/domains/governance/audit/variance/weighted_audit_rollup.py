"""Weighted audit rollups: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.adjustment.scheduled_audit_template import (
    ScheduledAuditTemplate,
    scheduled_audit_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedAuditRollupStatus(StrEnum):
    """Where a weighted audit rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedAuditRollup:
    """One weighted audit rollup, with what the planners need to act on it."""

    code: str
    label: str
    row_count: int
    null_ratio: float
    source: str
    status: WeightedAuditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAuditRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedAuditRollupStatus) -> bool:
        match self.status:
            case WeightedAuditRollupStatus.REQUESTED:
                return next_ == WeightedAuditRollupStatus.REVOKED or next_ == WeightedAuditRollupStatus.EXPIRED
            case WeightedAuditRollupStatus.GRANTED:
                return next_ == WeightedAuditRollupStatus.REVOKED or next_ == WeightedAuditRollupStatus.EXPIRED
            case WeightedAuditRollupStatus.REVOKED:
                match next_:
                    case WeightedAuditRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAuditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted audit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(self.null_ratio * float(self.row_count), 2)

    def copy(self) -> WeightedAuditRollup:
        return WeightedAuditRollup(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            null_ratio=self.null_ratio,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_audit_rollup(code: str, label: str) -> WeightedAuditRollup:
    """Starts a weighted audit rollup in status requested."""
    return WeightedAuditRollup(
        code=code,
        label=label,
        row_count=0,
        null_ratio=0.0,
        source="",
        status=WeightedAuditRollupStatus.REQUESTED,
    )


class WeightedAuditRollupRule(Protocol):
    """A rule a weighted audit rollup must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAuditRollup) -> list[str]: ...


@dataclass
class WeightedAuditRollupRequiredCodeRule:
    message: str

    def check(self, item: WeightedAuditRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditRollupLabelLengthRule:
    max_length: int

    def check(self, item: WeightedAuditRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditRollupSourceLengthRule:
    max_length: int

    def check(self, item: WeightedAuditRollup) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditRollupValidator:
    """Runs every rule of a weighted audit rollup."""

    rules: list[WeightedAuditRollupRule]

    def validate(self, item: WeightedAuditRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedAuditRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAuditRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_audit_rollup_validator() -> WeightedAuditRollupValidator:
    return WeightedAuditRollupValidator(
        rules=[WeightedAuditRollupRequiredCodeRule(message="weighted audit rollup needs a value"), WeightedAuditRollupLabelLengthRule(max_length=1000), WeightedAuditRollupSourceLengthRule(max_length=3600)],
    )


class WeightedAuditRollupStore(Protocol):
    """Keeps weighted audit rollups by code."""

    def find(self, code: str) -> WeightedAuditRollup | None: ...

    def save(self, item: WeightedAuditRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAuditRollup]: ...


@dataclass
class MemoryWeightedAuditRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAuditRollup]
    order: list[str]

    def find(self, code: str) -> WeightedAuditRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAuditRollup) -> None:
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

    def list(self) -> list[WeightedAuditRollup]:
        out: list[WeightedAuditRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_audit_rollup_store() -> WeightedAuditRollupStore:
    return MemoryWeightedAuditRollupStore(items={}, order=[])


@dataclass
class CachedWeightedAuditRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAuditRollupStore
    entries: dict[str, WeightedAuditRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAuditRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAuditRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAuditRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAuditRollup]:
        return self.inner.list()


def new_cached_weighted_audit_rollup_store(
    inner: MemoryWeightedAuditRollupStore,
    ttl: int,
    clock: Clock,
) -> WeightedAuditRollupStore:
    return CachedWeightedAuditRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAuditRollupQuery:
    """Selects weighted audit rollups. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAuditRollup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAuditRollup]) -> list[WeightedAuditRollup]:
        matched: list[WeightedAuditRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_audit_rollups(
    store: WeightedAuditRollupStore,
    query: WeightedAuditRollupQuery,
) -> list[WeightedAuditRollup]:
    return query.apply(store.list())


class WeightedAuditRollupModifier(Protocol):
    """One step of the weighted audit rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAuditRollup, value: float) -> float: ...


@dataclass
class TieredWeightedAuditRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedAuditRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedAuditRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAuditRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedAuditRollupRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: WeightedAuditRollup, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentWeightedAuditRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedAuditRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceWeightedAuditRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: WeightedAuditRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedAuditRollupEngine:
    """Runs the weighted audit rollup steps in order and keeps a trace of each."""

    steps: list[WeightedAuditRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedAuditRollup) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[WeightedAuditRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_audit_rollup_engine() -> WeightedAuditRollupEngine:
    return WeightedAuditRollupEngine(
        steps=[TieredWeightedAuditRollupAdjuster(bounds=[2494.0, 4181.0, 6664.0, 7984.0], rates=[0.95, 1.18, 1.07, 0.86]), RoundingWeightedAuditRollupAdjuster(step=0.25), WeightedAuditRollupRowCountOffsetAdjuster(weight=1.76), PercentWeightedAuditRollupAdjuster(percent=-21.0), SourceWeightedAuditRollupAdjuster(factors={"east": 1.18, "retail": 1.14, "online": 0.99})],
        trace=[],
        floor=4.1,
        ceiling=18588.7,
    )


@dataclass
class WeightedAuditRollupView:
    """How screens and exports show a weighted audit rollup."""

    code: str
    label: str
    row_count_text: str
    null_ratio_text: str
    source: str
    status_label: str


def to_weighted_audit_rollup_view(item: WeightedAuditRollup) -> WeightedAuditRollupView:
    return WeightedAuditRollupView(
        code=item.code,
        label=item.label,
        row_count_text=str(item.row_count),
        null_ratio_text=format(item.null_ratio, ".2f"),
        source=truncate(item.source, 120),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_audit_rollup_views(items: list[WeightedAuditRollup]) -> list[WeightedAuditRollupView]:
    views: list[WeightedAuditRollupView] = []
    for item in items:
        views.append(to_weighted_audit_rollup_view(item))
    return views


def sum_weighted_audit_rollup_view(view: WeightedAuditRollupView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_row_count) + parsed_null_ratio


@dataclass
class WeightedAuditRollupReport:
    """Totals of weighted audit rollups by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_audit_rollup_report(
    title: str,
    items: list[WeightedAuditRollup],
    clock: Clock,
) -> WeightedAuditRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedAuditRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_audit_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_weighted_audit_rollup(score: float) -> str:
    """Names the band a weighted audit rollup score falls in."""
    if score < 67.7:
        return "medium"
    if score < 73.5:
        return "high"
    if score < 78.2:
        return "elevated"
    if score < 94.0:
        return "minimal"
    return "ok"


def summarize_scheduled_audit_templates_for_rollup(items: list[ScheduledAuditTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_audit_rollups_from_template(items: list[ScheduledAuditTemplate]) -> list[WeightedAuditRollup]:
    out: list[WeightedAuditRollup] = []
    for item in items:
        derived = new_weighted_audit_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_weighted_audit_rollup(item: WeightedAuditRollup) -> str:
    return scheduled_audit_template_bucket(item.adjusted_value())
