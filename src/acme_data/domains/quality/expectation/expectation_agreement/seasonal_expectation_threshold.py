"""Seasonal expectation thresholds: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExpectationThresholdStatus(StrEnum):
    """Where a seasonal expectation threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalExpectationThreshold:
    """A seasonal expectation threshold as the expectation team keeps it."""

    code: str
    name: str
    batch_size: int
    freshness_hours: int
    segment: str
    status: SeasonalExpectationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExpectationThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExpectationThresholdStatus) -> bool:
        match self.status:
            case SeasonalExpectationThresholdStatus.IDLE:
                return next_ == SeasonalExpectationThresholdStatus.DRAINING
            case SeasonalExpectationThresholdStatus.WARMING:
                match next_:
                    case SeasonalExpectationThresholdStatus.DRAINING:
                        return True
                return False
            case SeasonalExpectationThresholdStatus.READY:
                return next_ == SeasonalExpectationThresholdStatus.DRAINING
            case SeasonalExpectationThresholdStatus.DRAINING:
                match next_:
                    case SeasonalExpectationThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExpectationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal expectation threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.batch_size) * float(self.freshness_hours), 2)

    def copy(self) -> SeasonalExpectationThreshold:
        return SeasonalExpectationThreshold(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_expectation_threshold(code: str, name: str) -> SeasonalExpectationThreshold:
    """Starts a seasonal expectation threshold in status idle."""
    return SeasonalExpectationThreshold(
        code=code,
        name=name,
        batch_size=0,
        freshness_hours=0,
        segment="",
        status=SeasonalExpectationThresholdStatus.IDLE,
    )


class SeasonalExpectationThresholdRule(Protocol):
    """A rule a seasonal expectation threshold must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExpectationThreshold) -> list[str]: ...


@dataclass
class SeasonalExpectationThresholdNameLengthRule:
    max_length: int

    def check(self, item: SeasonalExpectationThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExpectationThresholdCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExpectationThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExpectationThresholdFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExpectationThreshold) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExpectationThresholdBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExpectationThreshold) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExpectationThresholdValidator:
    """Runs every rule of a seasonal expectation threshold."""

    rules: list[SeasonalExpectationThresholdRule]

    def validate(self, item: SeasonalExpectationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExpectationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExpectationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_expectation_threshold_validator() -> SeasonalExpectationThresholdValidator:
    return SeasonalExpectationThresholdValidator(
        rules=[SeasonalExpectationThresholdNameLengthRule(max_length=1000), SeasonalExpectationThresholdCodeLengthRule(max_length=1000), SeasonalExpectationThresholdFreshnessHoursRangeRule(min=3600, max=86400), SeasonalExpectationThresholdBatchSizeRangeRule(min=64, max=1000)],
    )


class SeasonalExpectationThresholdStore(Protocol):
    """Keeps seasonal expectation thresholds by code."""

    def find(self, code: str) -> SeasonalExpectationThreshold | None: ...

    def save(self, item: SeasonalExpectationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExpectationThreshold]: ...


@dataclass
class MemorySeasonalExpectationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExpectationThreshold]
    order: list[str]

    def find(self, code: str) -> SeasonalExpectationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExpectationThreshold) -> None:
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

    def list(self) -> list[SeasonalExpectationThreshold]:
        out: list[SeasonalExpectationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_expectation_threshold_store() -> SeasonalExpectationThresholdStore:
    return MemorySeasonalExpectationThresholdStore(items={}, order=[])


@dataclass
class CachedSeasonalExpectationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExpectationThresholdStore
    entries: dict[str, SeasonalExpectationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExpectationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExpectationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExpectationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExpectationThreshold]:
        return self.inner.list()


def new_cached_seasonal_expectation_threshold_store(
    inner: MemorySeasonalExpectationThresholdStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExpectationThresholdStore:
    return CachedSeasonalExpectationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExpectationThresholdQuery:
    """Selects seasonal expectation thresholds. Empty fields match all."""

    segment: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExpectationThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExpectationThreshold]) -> list[SeasonalExpectationThreshold]:
        matched: list[SeasonalExpectationThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_expectation_thresholds(
    store: SeasonalExpectationThresholdStore,
    query: SeasonalExpectationThresholdQuery,
) -> list[SeasonalExpectationThreshold]:
    return query.apply(store.list())


class SeasonalExpectationThresholdAdjuster(Protocol):
    """One step of the seasonal expectation threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExpectationThreshold, value: float) -> float: ...


@dataclass
class SegmentSeasonalExpectationThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SeasonalExpectationThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalExpectationThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExpectationThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExpectationThresholdFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: SeasonalExpectationThreshold, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredSeasonalExpectationThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExpectationThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalExpectationThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExpectationThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalExpectationThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExpectationThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalExpectationThresholdEngine:
    """Runs the seasonal expectation threshold steps in order and keeps a trace of each."""

    steps: list[SeasonalExpectationThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalExpectationThreshold) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExpectationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_expectation_threshold_engine() -> SeasonalExpectationThresholdEngine:
    return SeasonalExpectationThresholdEngine(
        steps=[SegmentSeasonalExpectationThresholdAdjuster(factors={"west": 0.88}), PercentSeasonalExpectationThresholdAdjuster(percent=-8.8), SeasonalExpectationThresholdFreshnessHoursOffsetAdjuster(weight=1.46), TieredSeasonalExpectationThresholdAdjuster(bounds=[58.0, 9402.0], rates=[1.08, 1.17]), MinimumSeasonalExpectationThresholdAdjuster(minimum=2.5), CapSeasonalExpectationThresholdAdjuster(cap=6784.0)],
        trace=[],
        floor=4.9,
        ceiling=19771.4,
    )


@dataclass
class SeasonalExpectationThresholdView:
    """How screens and exports show a seasonal expectation threshold."""

    code: str
    name_text: str
    batch_size: str
    freshness_hours: str
    segment: str
    status_label: str


def to_seasonal_expectation_threshold_view(item: SeasonalExpectationThreshold) -> SeasonalExpectationThresholdView:
    return SeasonalExpectationThresholdView(
        code=item.code,
        name_text=item.name,
        batch_size=str(item.batch_size),
        freshness_hours=str(item.freshness_hours),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_expectation_threshold_views(
    items: list[SeasonalExpectationThreshold],
) -> list[SeasonalExpectationThresholdView]:
    views: list[SeasonalExpectationThresholdView] = []
    for item in items:
        views.append(to_seasonal_expectation_threshold_view(item))
    return views


def sum_seasonal_expectation_threshold_view(view: SeasonalExpectationThresholdView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_batch_size) + float(parsed_freshness_hours)


@dataclass
class SeasonalExpectationThresholdReport:
    """Totals of seasonal expectation thresholds by segment."""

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


def build_seasonal_expectation_threshold_report(
    title: str,
    items: list[SeasonalExpectationThreshold],
    clock: Clock,
) -> SeasonalExpectationThresholdReport:
    groups: dict[str, list[SeasonalExpectationThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExpectationThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return SeasonalExpectationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExpectationThresholdService:
    """Moves seasonal expectation thresholds through their life cycle and keeps a journal of what it did."""

    store: SeasonalExpectationThresholdStore
    validator: SeasonalExpectationThresholdValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExpectationThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExpectationThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExpectationThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_seasonal_expectation_threshold_service(
    store: SeasonalExpectationThresholdStore,
    clock: Clock,
) -> SeasonalExpectationThresholdService:
    return SeasonalExpectationThresholdService(
        store=store,
        validator=default_seasonal_expectation_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_expectation_threshold_engine(),
    )


def seasonal_expectation_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_expectation_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-expectation-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
