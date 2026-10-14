"""Backfill metrics: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.group.cursor_exception import CursorException
from acme_data.domains.ingestion.cursor.group.rolling_cursor_estimate import classify_rolling_cursor_estimate
from acme_data.domains.ingestion.throttle.override_item.regional_throttle_agreement import (
    normalize_regional_throttle_agreement_code,
)
from acme_data.domains.ingestion.throttle.override_item.throttle_summary import ThrottleSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BackfillMetricStatus(StrEnum):
    """Where a backfill metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillMetric:
    """The record of a backfill metric and its current status."""

    code: str
    title: str
    owner_id: str
    revision: int
    visible: bool
    created_at: int
    grace_days: int
    limit: int
    job_id: str
    status: BackfillMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillMetricStatus) -> bool:
        match self.status:
            case BackfillMetricStatus.DRAFT:
                match next_:
                    case BackfillMetricStatus.ACTIVE | BackfillMetricStatus.CLOSED:
                        return True
                return False
            case BackfillMetricStatus.PENDING:
                return next_ == BackfillMetricStatus.SUSPENDED or next_ == BackfillMetricStatus.CLOSED
            case BackfillMetricStatus.ACTIVE:
                match next_:
                    case BackfillMetricStatus.SUSPENDED:
                        return True
                return False
            case BackfillMetricStatus.SUSPENDED:
                match next_:
                    case BackfillMetricStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.revision) + float(self.created_at), 2)

    def copy(self) -> BackfillMetric:
        return BackfillMetric(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            revision=self.revision,
            visible=self.visible,
            created_at=self.created_at,
            grace_days=self.grace_days,
            limit=self.limit,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_backfill_metric(code: str, title: str) -> BackfillMetric:
    """Starts a backfill metric in status draft."""
    return BackfillMetric(
        code=code,
        title=title,
        owner_id="",
        revision=0,
        visible=False,
        created_at=0,
        grace_days=0,
        limit=0,
        job_id="",
        status=BackfillMetricStatus.DRAFT,
    )


class BackfillMetricRule(Protocol):
    """A rule a backfill metric must pass. Check returns its problems, or none."""

    def check(self, item: BackfillMetric) -> list[str]: ...


@dataclass
class BackfillMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: BackfillMetric) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BackfillMetricTitleLengthRule:
    max_length: int

    def check(self, item: BackfillMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillMetricRequiredCodeRule:
    message: str

    def check(self, item: BackfillMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillMetricValidator:
    """Runs every rule of a backfill metric."""

    rules: list[BackfillMetricRule]

    def validate(self, item: BackfillMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_metric_validator() -> BackfillMetricValidator:
    return BackfillMetricValidator(
        rules=[BackfillMetricLimitRangeRule(min=16, max=255), BackfillMetricTitleLengthRule(max_length=1000), BackfillMetricRequiredCodeRule(message="backfill metric needs a value")],
    )


class BackfillMetricStore(Protocol):
    """Keeps backfill metrics by code."""

    def find(self, code: str) -> BackfillMetric | None: ...

    def save(self, item: BackfillMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillMetric]: ...


@dataclass
class MemoryBackfillMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillMetric]
    order: list[str]

    def find(self, code: str) -> BackfillMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillMetric) -> None:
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

    def list(self) -> list[BackfillMetric]:
        out: list[BackfillMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_metric_store() -> BackfillMetricStore:
    return MemoryBackfillMetricStore(items={}, order=[])


@dataclass
class CachedBackfillMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillMetricStore
    entries: dict[str, BackfillMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillMetric]:
        return self.inner.list()


def new_cached_backfill_metric_store(
    inner: MemoryBackfillMetricStore,
    ttl: int,
    clock: Clock,
) -> BackfillMetricStore:
    return CachedBackfillMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillMetricQuery:
    """Selects backfill metrics. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillMetric]) -> list[BackfillMetric]:
        matched: list[BackfillMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_metrics(store: BackfillMetricStore, query: BackfillMetricQuery) -> list[BackfillMetric]:
    return query.apply(store.list())


class BackfillMetricAdjuster(Protocol):
    """One step of the backfill metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillMetric, value: float) -> float: ...


@dataclass
class TitleBackfillMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BackfillMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BackfillMetricLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: BackfillMetric, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TieredBackfillMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBackfillMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBackfillMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillMetricEngine:
    """Runs the backfill metric steps in order and keeps a trace of each."""

    steps: list[BackfillMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillMetric) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_metric_engine(flags: Registry) -> BackfillMetricEngine:
    return BackfillMetricEngine(
        steps=[TitleBackfillMetricAdjuster(factors={"retail": 1.34, "central": 0.81}), BackfillMetricLimitOffsetAdjuster(weight=0.75), TieredBackfillMetricAdjuster(bounds=[916.0, 3351.0, 8102.0], rates=[0.97, 1.08, 1.16]), PercentBackfillMetricAdjuster(percent=-20.1), FlaggedBackfillMetricAdjuster(flags=flags, flag="backfill-metric-adaptive", percent=3.4)],
        trace=[],
        floor=1.0,
        ceiling=63249.9,
    )


@dataclass
class BackfillMetricManager:
    """Moves backfill metrics through their life cycle and keeps a journal of what it did."""

    store: BackfillMetricStore
    validator: BackfillMetricValidator
    clock: Clock
    journal: list[str]
    engine: BackfillMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillMetricStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillMetricStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill metric {code} not found")
        result = self.engine.compute(item)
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


def new_backfill_metric_manager(store: BackfillMetricStore, clock: Clock, flags: Registry) -> BackfillMetricManager:
    return BackfillMetricManager(
        store=store,
        validator=default_backfill_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_metric_engine(flags),
    )


def backfill_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_backfill_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def backfill_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_cursor_exceptions_for_metric(items: list[CursorException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_backfill_metrics_from_exception(items: list[CursorException]) -> list[BackfillMetric]:
    out: list[BackfillMetric] = []
    for item in items:
        derived = new_backfill_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_backfill_metric(item: BackfillMetric) -> str:
    return classify_rolling_cursor_estimate(item.net_value())


def summarize_throttle_summaries_for_metric(items: list[ThrottleSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_backfill_metrics_from_summary(items: list[ThrottleSummary]) -> list[BackfillMetric]:
    out: list[BackfillMetric] = []
    for item in items:
        derived = new_backfill_metric(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_backfill_metric(item: BackfillMetric) -> str:
    return normalize_regional_throttle_agreement_code(item.code)
