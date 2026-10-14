"""Metric tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricTierStatus(StrEnum):
    """Where a metric tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MetricTier:
    """The record of a metric tier and its current status."""

    code: str
    label: str
    segment: str
    active: bool
    retries: int
    visible: bool
    status: MetricTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MetricTierStatus) -> bool:
        match self.status:
            case MetricTierStatus.DRAFT:
                match next_:
                    case MetricTierStatus.ACTIVE | MetricTierStatus.CLOSED:
                        return True
                return False
            case MetricTierStatus.PENDING:
                match next_:
                    case MetricTierStatus.ACTIVE | MetricTierStatus.SUSPENDED:
                        return True
                return False
            case MetricTierStatus.ACTIVE:
                return next_ == MetricTierStatus.SUSPENDED or next_ == MetricTierStatus.CLOSED
            case MetricTierStatus.SUSPENDED:
                match next_:
                    case MetricTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric tier'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> MetricTier:
        return MetricTier(
            code=self.code,
            label=self.label,
            segment=self.segment,
            active=self.active,
            retries=self.retries,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_metric_tier(code: str, label: str) -> MetricTier:
    """Starts a metric tier in status draft."""
    return MetricTier(
        code=code,
        label=label,
        segment="",
        active=False,
        retries=0,
        visible=False,
        status=MetricTierStatus.DRAFT,
    )


class MetricTierRule(Protocol):
    """A rule a metric tier must pass. Check returns its problems, or none."""

    def check(self, item: MetricTier) -> list[str]: ...


@dataclass
class MetricTierAllowedLabelRule:
    allowed: list[str]

    def check(self, item: MetricTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class MetricTierActiveGuardRule:
    limit: int

    def check(self, item: MetricTier) -> list[str]:
        if item.active and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while active"]
        return []


@dataclass
class MetricTierRequiredCodeRule:
    message: str

    def check(self, item: MetricTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricTierRetriesRangeRule:
    min: int
    max: int

    def check(self, item: MetricTier) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class MetricTierValidator:
    """Runs every rule of a metric tier."""

    rules: list[MetricTierRule]

    def validate(self, item: MetricTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_tier_validator() -> MetricTierValidator:
    return MetricTierValidator(
        rules=[MetricTierAllowedLabelRule(allowed=[]), MetricTierActiveGuardRule(limit=1000), MetricTierRequiredCodeRule(message="metric tier needs a value"), MetricTierRetriesRangeRule(min=64, max=1000)],
    )


class MetricTierStore(Protocol):
    """Keeps metric tiers by code."""

    def find(self, code: str) -> MetricTier | None: ...

    def save(self, item: MetricTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricTier]: ...


@dataclass
class MemoryMetricTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricTier]
    order: list[str]

    def find(self, code: str) -> MetricTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricTier) -> None:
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

    def list(self) -> list[MetricTier]:
        out: list[MetricTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_tier_store() -> MetricTierStore:
    return MemoryMetricTierStore(items={}, order=[])


@dataclass
class CachedMetricTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricTierStore
    entries: dict[str, MetricTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricTier]:
        return self.inner.list()


def new_cached_metric_tier_store(inner: MemoryMetricTierStore, ttl: int, clock: Clock) -> MetricTierStore:
    return CachedMetricTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricTierQuery:
    """Selects metric tiers. Empty fields match all."""

    segment: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricTier) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricTier]) -> list[MetricTier]:
        matched: list[MetricTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_tiers(store: MetricTierStore, query: MetricTierQuery) -> list[MetricTier]:
    return query.apply(store.list())


class MetricTierFactor(Protocol):
    """One step of the metric tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricTier, value: float) -> float: ...


@dataclass
class TieredMetricTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMetricTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMetricTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMetricTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMetricTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentMetricTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: MetricTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricTierEngine:
    """Runs the metric tier steps in order and keeps a trace of each."""

    steps: list[MetricTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricTier) -> float:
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

    def evaluate_all(self, items: list[MetricTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_tier_engine(flags: Registry) -> MetricTierEngine:
    return MetricTierEngine(
        steps=[TieredMetricTierAdjuster(bounds=[1072.0, 4754.0, 7687.0], rates=[1.11, 1.18, 0.95]), PercentMetricTierAdjuster(percent=22.5), FlaggedMetricTierAdjuster(flags=flags, flag="metric-tier-tiered", percent=-7.9), RoundingMetricTierAdjuster(step=1.0), CapMetricTierAdjuster(cap=35650.0), SegmentMetricTierAdjuster(factors={"west": 0.81, "online": 0.79, "north": 1.05})],
        trace=[],
        floor=0.6,
        ceiling=90056.5,
    )


@dataclass
class MetricTierView:
    """How screens and exports show a metric tier."""

    code: str
    label: str
    segment: str
    active: str
    retries: str
    visible_text: str
    status_label: str


def to_metric_tier_view(item: MetricTier) -> MetricTierView:
    return MetricTierView(
        code=item.code,
        label=truncate(item.label, 80),
        segment=truncate(item.segment, 120),
        active=f"{item.active}",
        retries=str(item.retries),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_metric_tier_views(items: list[MetricTier]) -> list[MetricTierView]:
    views: list[MetricTierView] = []
    for item in items:
        views.append(to_metric_tier_view(item))
    return views


def sum_metric_tier_view(view: MetricTierView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class MetricTierReport:
    """Totals of metric tiers by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_metric_tier_report(title: str, items: list[MetricTier], clock: Clock) -> MetricTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return MetricTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MetricTierWorkflow:
    """Moves metric tiers through their life cycle and keeps a journal of what it did."""

    store: MetricTierStore
    validator: MetricTierValidator
    clock: Clock
    journal: list[str]
    engine: MetricTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_tier_workflow(store: MetricTierStore, clock: Clock, flags: Registry) -> MetricTierWorkflow:
    return MetricTierWorkflow(
        store=store,
        validator=default_metric_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_tier_engine(flags),
    )


def metric_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_metric_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
