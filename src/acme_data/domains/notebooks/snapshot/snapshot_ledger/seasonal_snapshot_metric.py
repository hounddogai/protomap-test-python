"""Seasonal snapshot metrics: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_group.capped_cell_run_group import classify_capped_cell_run_group
from acme_data.domains.notebooks.cell_run.run_group.strict_cell_run_budget import StrictCellRunBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalSnapshotMetricStatus(StrEnum):
    """Where a seasonal snapshot metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalSnapshotMetric:
    """A seasonal snapshot metric as the snapshot team keeps it."""

    code: str
    title: str
    pinned: bool
    timezone: str
    created_at: int
    drift: float
    row_count: int
    status: SeasonalSnapshotMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotMetricStatus) -> bool:
        match self.status:
            case SeasonalSnapshotMetricStatus.OPEN:
                return next_ == SeasonalSnapshotMetricStatus.ARCHIVED
            case SeasonalSnapshotMetricStatus.IN_REVIEW:
                return next_ == SeasonalSnapshotMetricStatus.RESOLVED
            case SeasonalSnapshotMetricStatus.RESOLVED:
                match next_:
                    case SeasonalSnapshotMetricStatus.REOPENED | SeasonalSnapshotMetricStatus.ARCHIVED:
                        return True
                return False
            case SeasonalSnapshotMetricStatus.REOPENED:
                match next_:
                    case SeasonalSnapshotMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSnapshotMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal snapshot metric'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.drift - float(self.created_at), 2)

    def copy(self) -> SeasonalSnapshotMetric:
        return SeasonalSnapshotMetric(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            timezone=self.timezone,
            created_at=self.created_at,
            drift=self.drift,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_snapshot_metric(code: str, title: str) -> SeasonalSnapshotMetric:
    """Starts a seasonal snapshot metric in status open."""
    return SeasonalSnapshotMetric(
        code=code,
        title=title,
        pinned=False,
        timezone="",
        created_at=0,
        drift=0.0,
        row_count=0,
        status=SeasonalSnapshotMetricStatus.OPEN,
    )


class SeasonalSnapshotMetricRule(Protocol):
    """A rule a seasonal snapshot metric must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSnapshotMetric) -> list[str]: ...


@dataclass
class SeasonalSnapshotMetricRequiredTitleRule:
    message: str

    def check(self, item: SeasonalSnapshotMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotMetricRequiredTimezoneRule:
    message: str

    def check(self, item: SeasonalSnapshotMetric) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotMetricRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalSnapshotMetric) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalSnapshotMetricCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalSnapshotMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSnapshotMetricValidator:
    """Runs every rule of a seasonal snapshot metric."""

    rules: list[SeasonalSnapshotMetricRule]

    def validate(self, item: SeasonalSnapshotMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalSnapshotMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSnapshotMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_snapshot_metric_validator() -> SeasonalSnapshotMetricValidator:
    return SeasonalSnapshotMetricValidator(
        rules=[SeasonalSnapshotMetricRequiredTitleRule(message="seasonal snapshot metric needs an entry"), SeasonalSnapshotMetricRequiredTimezoneRule(message="seasonal snapshot metric needs a value"), SeasonalSnapshotMetricRowCountRangeRule(min=64, max=1000), SeasonalSnapshotMetricCodeLengthRule(max_length=86400)],
    )


class SeasonalSnapshotMetricStore(Protocol):
    """Keeps seasonal snapshot metrics by code."""

    def find(self, code: str) -> SeasonalSnapshotMetric | None: ...

    def save(self, item: SeasonalSnapshotMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSnapshotMetric]: ...


@dataclass
class MemorySeasonalSnapshotMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSnapshotMetric]
    order: list[str]

    def find(self, code: str) -> SeasonalSnapshotMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSnapshotMetric) -> None:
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

    def list(self) -> list[SeasonalSnapshotMetric]:
        out: list[SeasonalSnapshotMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_snapshot_metric_store() -> SeasonalSnapshotMetricStore:
    return MemorySeasonalSnapshotMetricStore(items={}, order=[])


@dataclass
class CachedSeasonalSnapshotMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSnapshotMetricStore
    entries: dict[str, SeasonalSnapshotMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSnapshotMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSnapshotMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSnapshotMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSnapshotMetric]:
        return self.inner.list()


def new_cached_seasonal_snapshot_metric_store(
    inner: MemorySeasonalSnapshotMetricStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSnapshotMetricStore:
    return CachedSeasonalSnapshotMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSnapshotMetricQuery:
    """Selects seasonal snapshot metrics. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSnapshotMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSnapshotMetric]) -> list[SeasonalSnapshotMetric]:
        matched: list[SeasonalSnapshotMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_snapshot_metrics(
    store: SeasonalSnapshotMetricStore,
    query: SeasonalSnapshotMetricQuery,
) -> list[SeasonalSnapshotMetric]:
    return query.apply(store.list())


class SeasonalSnapshotMetricAdjuster(Protocol):
    """One step of the seasonal snapshot metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalSnapshotMetric, value: float) -> float: ...


@dataclass
class FlaggedSeasonalSnapshotMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalSnapshotMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalSnapshotMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalSnapshotMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalSnapshotMetricCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: SeasonalSnapshotMetric, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class MinimumSeasonalSnapshotMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalSnapshotMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalSnapshotMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalSnapshotMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalSnapshotMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalSnapshotMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalSnapshotMetricEngine:
    """Runs the seasonal snapshot metric steps in order and keeps a trace of each."""

    steps: list[SeasonalSnapshotMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalSnapshotMetric) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalSnapshotMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_snapshot_metric_engine(flags: Registry) -> SeasonalSnapshotMetricEngine:
    return SeasonalSnapshotMetricEngine(
        steps=[FlaggedSeasonalSnapshotMetricAdjuster(flags=flags, flag="seasonal-snapshot-metric-default", percent=3.5), RoundingSeasonalSnapshotMetricAdjuster(step=0.25), SeasonalSnapshotMetricCreatedAtOffsetAdjuster(weight=0.22), MinimumSeasonalSnapshotMetricAdjuster(minimum=17.0), PercentSeasonalSnapshotMetricAdjuster(percent=8.8), TieredSeasonalSnapshotMetricAdjuster(bounds=[1289.0, 4543.0, 5933.0], rates=[0.92, 0.92, 1.17])],
        trace=[],
        floor=1.4,
        ceiling=8562.0,
    )


@dataclass
class SeasonalSnapshotMetricView:
    """How screens and exports show a seasonal snapshot metric."""

    code: str
    title: str
    pinned: str
    timezone: str
    created_at_text: str
    drift: str
    row_count_text: str
    status_label: str


def to_seasonal_snapshot_metric_view(item: SeasonalSnapshotMetric) -> SeasonalSnapshotMetricView:
    return SeasonalSnapshotMetricView(
        code=item.code,
        title=item.title,
        pinned=f"{item.pinned}",
        timezone=item.timezone,
        created_at_text=str(item.created_at),
        drift=format(item.drift, ".2f"),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_snapshot_metric_views(items: list[SeasonalSnapshotMetric]) -> list[SeasonalSnapshotMetricView]:
    views: list[SeasonalSnapshotMetricView] = []
    for item in items:
        views.append(to_seasonal_snapshot_metric_view(item))
    return views


def sum_seasonal_snapshot_metric_view(view: SeasonalSnapshotMetricView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_drift = float(view.drift)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_created_at) + parsed_drift + float(parsed_row_count)


@dataclass
class SeasonalSnapshotMetricCoordinator:
    """Moves seasonal snapshot metrics through their life cycle and keeps a journal of what it did."""

    store: SeasonalSnapshotMetricStore
    validator: SeasonalSnapshotMetricValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalSnapshotMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal snapshot metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalSnapshotMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal snapshot metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalSnapshotMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal snapshot metric {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_snapshot_metric_coordinator(
    store: SeasonalSnapshotMetricStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalSnapshotMetricCoordinator:
    return SeasonalSnapshotMetricCoordinator(
        store=store,
        validator=default_seasonal_snapshot_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_snapshot_metric_engine(flags),
    )


def classify_seasonal_snapshot_metric(score: float) -> str:
    """Names the band a seasonal snapshot metric score falls in."""
    if score < 16.7:
        return "high"
    if score < 31.5:
        return "watch"
    if score < 47.6:
        return "ok"
    if score < 75.5:
        return "critical"
    return "medium"


def seasonal_snapshot_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_seasonal_snapshot_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-snapshot-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_cell_run_budgets_for_metric(items: list[StrictCellRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_snapshot_metrics_from_budget(items: list[StrictCellRunBudget]) -> list[SeasonalSnapshotMetric]:
    out: list[SeasonalSnapshotMetric] = []
    for item in items:
        derived = new_seasonal_snapshot_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_seasonal_snapshot_metric(item: SeasonalSnapshotMetric) -> str:
    return classify_capped_cell_run_group(item.effective_exposure())
