"""Regional throttle metrics: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalThrottleMetricStatus(StrEnum):
    """Where a regional throttle metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalThrottleMetric:
    """A regional throttle metric. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    maximum: float
    ceiling: float
    batch_size: int
    owner_team: str
    source: str
    attempts: int
    starts_at: int
    column: str
    status: RegionalThrottleMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalThrottleMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalThrottleMetricStatus) -> bool:
        match self.status:
            case RegionalThrottleMetricStatus.OPEN:
                return next_ == RegionalThrottleMetricStatus.ARCHIVED
            case RegionalThrottleMetricStatus.IN_REVIEW:
                match next_:
                    case RegionalThrottleMetricStatus.REOPENED | RegionalThrottleMetricStatus.ARCHIVED:
                        return True
                return False
            case RegionalThrottleMetricStatus.RESOLVED:
                return next_ == RegionalThrottleMetricStatus.ARCHIVED
            case RegionalThrottleMetricStatus.REOPENED:
                return next_ == RegionalThrottleMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalThrottleMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional throttle metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(self.maximum * float(self.attempts), 2)

    def copy(self) -> RegionalThrottleMetric:
        return RegionalThrottleMetric(
            code=self.code,
            label=self.label,
            visible=self.visible,
            maximum=self.maximum,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            owner_team=self.owner_team,
            source=self.source,
            attempts=self.attempts,
            starts_at=self.starts_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_throttle_metric(code: str, label: str) -> RegionalThrottleMetric:
    """Starts a regional throttle metric in status open."""
    return RegionalThrottleMetric(
        code=code,
        label=label,
        visible=False,
        maximum=0.0,
        ceiling=0.0,
        batch_size=0,
        owner_team="",
        source="",
        attempts=0,
        starts_at=0,
        column="",
        status=RegionalThrottleMetricStatus.OPEN,
    )


class RegionalThrottleMetricRule(Protocol):
    """A rule a regional throttle metric must pass. Check returns its problems, or none."""

    def check(self, item: RegionalThrottleMetric) -> list[str]: ...


@dataclass
class RegionalThrottleMetricVisibleGuardRule:
    limit: float

    def check(self, item: RegionalThrottleMetric) -> list[str]:
        if item.visible and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while visible"]
        return []


@dataclass
class RegionalThrottleMetricRequiredCodeRule:
    message: str

    def check(self, item: RegionalThrottleMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleMetricAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalThrottleMetric) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalThrottleMetricBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RegionalThrottleMetric) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RegionalThrottleMetricValidator:
    """Runs every rule of a regional throttle metric."""

    rules: list[RegionalThrottleMetricRule]

    def validate(self, item: RegionalThrottleMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalThrottleMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalThrottleMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_throttle_metric_validator() -> RegionalThrottleMetricValidator:
    return RegionalThrottleMetricValidator(
        rules=[RegionalThrottleMetricVisibleGuardRule(limit=5.3), RegionalThrottleMetricRequiredCodeRule(message="regional throttle metric needs an entry"), RegionalThrottleMetricAttemptsRangeRule(min=32, max=86400), RegionalThrottleMetricBatchSizeRangeRule(min=64, max=80)],
    )


class RegionalThrottleMetricStore(Protocol):
    """Keeps regional throttle metrics by code."""

    def find(self, code: str) -> RegionalThrottleMetric | None: ...

    def save(self, item: RegionalThrottleMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalThrottleMetric]: ...


@dataclass
class MemoryRegionalThrottleMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalThrottleMetric]
    order: list[str]

    def find(self, code: str) -> RegionalThrottleMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalThrottleMetric) -> None:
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

    def list(self) -> list[RegionalThrottleMetric]:
        out: list[RegionalThrottleMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_throttle_metric_store() -> RegionalThrottleMetricStore:
    return MemoryRegionalThrottleMetricStore(items={}, order=[])


@dataclass
class CachedRegionalThrottleMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalThrottleMetricStore
    entries: dict[str, RegionalThrottleMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalThrottleMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalThrottleMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalThrottleMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalThrottleMetric]:
        return self.inner.list()


def new_cached_regional_throttle_metric_store(
    inner: MemoryRegionalThrottleMetricStore,
    ttl: int,
    clock: Clock,
) -> RegionalThrottleMetricStore:
    return CachedRegionalThrottleMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalThrottleMetricQuery:
    """Selects regional throttle metrics. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalThrottleMetric) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalThrottleMetric]) -> list[RegionalThrottleMetric]:
        matched: list[RegionalThrottleMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_throttle_metrics(
    store: RegionalThrottleMetricStore,
    query: RegionalThrottleMetricQuery,
) -> list[RegionalThrottleMetric]:
    return query.apply(store.list())


class RegionalThrottleMetricStep(Protocol):
    """One step of the regional throttle metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalThrottleMetric, value: float) -> float: ...


@dataclass
class RoundingRegionalThrottleMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalThrottleMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalThrottleMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalThrottleMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalThrottleMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalThrottleMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalThrottleMetricEngine:
    """Runs the regional throttle metric steps in order and keeps a trace of each."""

    steps: list[RegionalThrottleMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalThrottleMetric) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[RegionalThrottleMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_throttle_metric_engine() -> RegionalThrottleMetricEngine:
    return RegionalThrottleMetricEngine(
        steps=[RoundingRegionalThrottleMetricAdjuster(step=5.0), CapRegionalThrottleMetricAdjuster(cap=43908.0), PercentRegionalThrottleMetricAdjuster(percent=-9.4)],
        trace=[],
        floor=2.6,
        ceiling=96347.2,
    )


@dataclass
class RegionalThrottleMetricView:
    """How screens and exports show a regional throttle metric."""

    code: str
    label_text: str
    visible_text: str
    maximum_text: str
    ceiling_text: str
    batch_size: str
    owner_team: str
    source_text: str
    attempts: str
    starts_at_text: str
    column_text: str
    status_label: str


def to_regional_throttle_metric_view(item: RegionalThrottleMetric) -> RegionalThrottleMetricView:
    return RegionalThrottleMetricView(
        code=item.code,
        label_text=item.label,
        visible_text=f"{item.visible}",
        maximum_text=format(item.maximum, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        batch_size=str(item.batch_size),
        owner_team=item.owner_team,
        source_text=item.source,
        attempts=str(item.attempts),
        starts_at_text=str(item.starts_at),
        column_text=truncate(item.column, 80),
        status_label=f"{item.status}".upper(),
    )


def to_regional_throttle_metric_views(items: list[RegionalThrottleMetric]) -> list[RegionalThrottleMetricView]:
    views: list[RegionalThrottleMetricView] = []
    for item in items:
        views.append(to_regional_throttle_metric_view(item))
    return views


def sum_regional_throttle_metric_view(view: RegionalThrottleMetricView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_ceiling = float(view.ceiling_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_maximum + parsed_ceiling + float(parsed_batch_size)


@dataclass
class RegionalThrottleMetricReport:
    """Totals of regional throttle metrics by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_regional_throttle_metric_report(
    title: str,
    items: list[RegionalThrottleMetric],
    clock: Clock,
) -> RegionalThrottleMetricReport:
    groups: dict[str, list[RegionalThrottleMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalThrottleMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return RegionalThrottleMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_regional_throttle_metric(score: float) -> str:
    """Names the band a regional throttle metric score falls in."""
    if score < 9.3:
        return "ok"
    if score < 43.9:
        return "watch"
    if score < 47.9:
        return "minimal"
    return "critical"


def merge_regional_throttle_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_throttle_metric_code(code: str) -> str:
    """Puts a regional throttle metric code in its canonical RTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTM-"):
        return clean
    return f"RTM-{clean.replace(' ', '-')}"
