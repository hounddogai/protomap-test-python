"""Measure bundles: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureBundleStatus(StrEnum):
    """Where a measure bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MeasureBundle:
    """One measure bundle, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    maximum: float
    schema_version: int
    accuracy: float
    expires_at: int
    window_days: int
    segment: str
    capacity: int
    status: MeasureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MeasureBundleStatus) -> bool:
        match self.status:
            case MeasureBundleStatus.NEW:
                return next_ == MeasureBundleStatus.RUNNING
            case MeasureBundleStatus.QUEUED:
                return next_ == MeasureBundleStatus.FAILED
            case MeasureBundleStatus.RUNNING:
                return next_ == MeasureBundleStatus.DONE or next_ == MeasureBundleStatus.FAILED
            case MeasureBundleStatus.DONE:
                return next_ == MeasureBundleStatus.FAILED
        return False

    def move_to(self, next_: MeasureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(self.accuracy + float(self.capacity), 2)

    def copy(self) -> MeasureBundle:
        return MeasureBundle(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            maximum=self.maximum,
            schema_version=self.schema_version,
            accuracy=self.accuracy,
            expires_at=self.expires_at,
            window_days=self.window_days,
            segment=self.segment,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_measure_bundle(code: str, title: str) -> MeasureBundle:
    """Starts a measure bundle in status new."""
    return MeasureBundle(
        code=code,
        title=title,
        watermark=0,
        maximum=0.0,
        schema_version=0,
        accuracy=0.0,
        expires_at=0,
        window_days=0,
        segment="",
        capacity=0,
        status=MeasureBundleStatus.NEW,
    )


class MeasureBundleRule(Protocol):
    """A rule a measure bundle must pass. Check returns its problems, or none."""

    def check(self, item: MeasureBundle) -> list[str]: ...


@dataclass
class MeasureBundleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: MeasureBundle) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class MeasureBundleCodePrefixRule:
    prefix: str

    def check(self, item: MeasureBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureBundleRequiredCodeRule:
    message: str

    def check(self, item: MeasureBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MeasureBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class MeasureBundleRequiredSegmentRule:
    message: str

    def check(self, item: MeasureBundle) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureBundleValidator:
    """Runs every rule of a measure bundle."""

    rules: list[MeasureBundleRule]

    def validate(self, item: MeasureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_bundle_validator() -> MeasureBundleValidator:
    return MeasureBundleValidator(
        rules=[MeasureBundleAccuracyRangeRule(min=1.6, max=1053.0), MeasureBundleCodePrefixRule(prefix="Q"), MeasureBundleRequiredCodeRule(message="measure bundle needs a value"), MeasureBundleAllowedCodeRule(allowed=["lenient"]), MeasureBundleRequiredSegmentRule(message="measure bundle needs an entry")],
    )


class MeasureBundleStore(Protocol):
    """Keeps measure bundles by code."""

    def find(self, code: str) -> MeasureBundle | None: ...

    def save(self, item: MeasureBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureBundle]: ...


@dataclass
class MemoryMeasureBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureBundle]
    order: list[str]

    def find(self, code: str) -> MeasureBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureBundle) -> None:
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

    def list(self) -> list[MeasureBundle]:
        out: list[MeasureBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_bundle_store() -> MeasureBundleStore:
    return MemoryMeasureBundleStore(items={}, order=[])


@dataclass
class CachedMeasureBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureBundleStore
    entries: dict[str, MeasureBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureBundle]:
        return self.inner.list()


def new_cached_measure_bundle_store(inner: MemoryMeasureBundleStore, ttl: int, clock: Clock) -> MeasureBundleStore:
    return CachedMeasureBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureBundleQuery:
    """Selects measure bundles. Empty fields match all."""

    segment: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureBundle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureBundle]) -> list[MeasureBundle]:
        matched: list[MeasureBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_bundles(store: MeasureBundleStore, query: MeasureBundleQuery) -> list[MeasureBundle]:
    return query.apply(store.list())


class MeasureBundleStep(Protocol):
    """One step of the measure bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureBundle, value: float) -> float: ...


@dataclass
class PercentMeasureBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasureBundleWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: MeasureBundle, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedMeasureBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMeasureBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureBundleEngine:
    """Runs the measure bundle steps in order and keeps a trace of each."""

    steps: list[MeasureBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureBundle) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[MeasureBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_bundle_engine(flags: Registry) -> MeasureBundleEngine:
    return MeasureBundleEngine(
        steps=[PercentMeasureBundleAdjuster(percent=-21.9), MeasureBundleWindowDaysOffsetAdjuster(weight=1.24), FlaggedMeasureBundleAdjuster(flags=flags, flag="measure-bundle-pending", percent=-4.0), CapMeasureBundleAdjuster(cap=35357.0)],
        trace=[],
        floor=2.9,
        ceiling=14599.0,
    )


@dataclass
class MeasureBundleReport:
    """Totals of measure bundles by segment."""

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


def build_measure_bundle_report(title: str, items: list[MeasureBundle], clock: Clock) -> MeasureBundleReport:
    groups: dict[str, list[MeasureBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MeasureBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return MeasureBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_measure_bundle_code(code: str) -> str:
    """Puts a measure bundle code in its canonical MB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MB-"):
        return clean
    return f"MB-{clean.replace(' ', '-')}"


def measure_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def measure_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74708.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74708.0:
            break
        spent += amount
        accepted += 1
    return accepted
