"""Seasonal export mappings: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExportMappingStatus(StrEnum):
    """Where a seasonal export mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalExportMapping:
    """The record of a seasonal export mapping and its current status."""

    code: str
    title: str
    updated_at: int
    name: str
    channel: str
    maximum: float
    retries: int
    status: SeasonalExportMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExportMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExportMappingStatus) -> bool:
        match self.status:
            case SeasonalExportMappingStatus.IDLE:
                return next_ == SeasonalExportMappingStatus.READY
            case SeasonalExportMappingStatus.WARMING:
                return next_ == SeasonalExportMappingStatus.DRAINING or next_ == SeasonalExportMappingStatus.STOPPED
            case SeasonalExportMappingStatus.READY:
                match next_:
                    case SeasonalExportMappingStatus.DRAINING | SeasonalExportMappingStatus.STOPPED:
                        return True
                return False
            case SeasonalExportMappingStatus.DRAINING:
                return next_ == SeasonalExportMappingStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalExportMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal export mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(float(self.updated_at) * self.maximum, 2)

    def copy(self) -> SeasonalExportMapping:
        return SeasonalExportMapping(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            name=self.name,
            channel=self.channel,
            maximum=self.maximum,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_export_mapping(code: str, title: str) -> SeasonalExportMapping:
    """Starts a seasonal export mapping in status idle."""
    return SeasonalExportMapping(
        code=code,
        title=title,
        updated_at=0,
        name="",
        channel="",
        maximum=0.0,
        retries=0,
        status=SeasonalExportMappingStatus.IDLE,
    )


class SeasonalExportMappingRule(Protocol):
    """A rule a seasonal export mapping must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExportMapping) -> list[str]: ...


@dataclass
class SeasonalExportMappingNameLengthRule:
    max_length: int

    def check(self, item: SeasonalExportMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportMappingRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExportMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportMappingAllowedChannelRule:
    allowed: list[str]

    def check(self, item: SeasonalExportMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class SeasonalExportMappingValidator:
    """Runs every rule of a seasonal export mapping."""

    rules: list[SeasonalExportMappingRule]

    def validate(self, item: SeasonalExportMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExportMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExportMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_export_mapping_validator() -> SeasonalExportMappingValidator:
    return SeasonalExportMappingValidator(
        rules=[SeasonalExportMappingNameLengthRule(max_length=1000), SeasonalExportMappingRequiredCodeRule(message="seasonal export mapping needs an entry"), SeasonalExportMappingAllowedChannelRule(allowed=[])],
    )


class SeasonalExportMappingStore(Protocol):
    """Keeps seasonal export mappings by code."""

    def find(self, code: str) -> SeasonalExportMapping | None: ...

    def save(self, item: SeasonalExportMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExportMapping]: ...


@dataclass
class MemorySeasonalExportMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExportMapping]
    order: list[str]

    def find(self, code: str) -> SeasonalExportMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExportMapping) -> None:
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

    def list(self) -> list[SeasonalExportMapping]:
        out: list[SeasonalExportMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_export_mapping_store() -> SeasonalExportMappingStore:
    return MemorySeasonalExportMappingStore(items={}, order=[])


@dataclass
class CachedSeasonalExportMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExportMappingStore
    entries: dict[str, SeasonalExportMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExportMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExportMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExportMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExportMapping]:
        return self.inner.list()


def new_cached_seasonal_export_mapping_store(
    inner: MemorySeasonalExportMappingStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExportMappingStore:
    return CachedSeasonalExportMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExportMappingQuery:
    """Selects seasonal export mappings. Empty fields match all."""

    channel: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExportMapping) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExportMapping]) -> list[SeasonalExportMapping]:
        matched: list[SeasonalExportMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_export_mappings(
    store: SeasonalExportMappingStore,
    query: SeasonalExportMappingQuery,
) -> list[SeasonalExportMapping]:
    return query.apply(store.list())


class SeasonalExportMappingFactor(Protocol):
    """One step of the seasonal export mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExportMapping, value: float) -> float: ...


@dataclass
class SeasonalExportMappingUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: SeasonalExportMapping, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredSeasonalExportMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExportMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalExportMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExportMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalExportMappingEngine:
    """Runs the seasonal export mapping steps in order and keeps a trace of each."""

    steps: list[SeasonalExportMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalExportMapping) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExportMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_export_mapping_engine() -> SeasonalExportMappingEngine:
    return SeasonalExportMappingEngine(
        steps=[SeasonalExportMappingUpdatedAtOffsetAdjuster(weight=0.67), TieredSeasonalExportMappingAdjuster(bounds=[1545.0, 6612.0], rates=[0.85, 0.99]), RoundingSeasonalExportMappingAdjuster(step=5.0)],
        trace=[],
        floor=0.2,
        ceiling=24101.7,
    )


@dataclass
class SeasonalExportMappingReport:
    """Totals of seasonal export mappings by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_seasonal_export_mapping_report(
    title: str,
    items: list[SeasonalExportMapping],
    clock: Clock,
) -> SeasonalExportMappingReport:
    groups: dict[str, list[SeasonalExportMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExportMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return SeasonalExportMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExportMappingDesk:
    """Moves seasonal export mappings through their life cycle and keeps a journal of what it did."""

    store: SeasonalExportMappingStore
    validator: SeasonalExportMappingValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExportMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal export mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExportMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal export mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExportMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal export mapping {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_export_mapping_desk(store: SeasonalExportMappingStore, clock: Clock) -> SeasonalExportMappingDesk:
    return SeasonalExportMappingDesk(
        store=store,
        validator=default_seasonal_export_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_export_mapping_engine(),
    )


def seasonal_export_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_seasonal_export_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-export-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_seasonal_export_mapping(score: float) -> str:
    """Names the band a seasonal export mapping score falls in."""
    if score < 11.2:
        return "high"
    if score < 14.6:
        return "low"
    if score < 66.5:
        return "watch"
    return "minimal"


def seasonal_export_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
