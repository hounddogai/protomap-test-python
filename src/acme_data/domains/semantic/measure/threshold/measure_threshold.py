"""Measure thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MeasureThresholdStatus(StrEnum):
    """Where a measure threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureThreshold:
    """A measure threshold as the measure team keeps it."""

    code: str
    title: str
    segment: str
    sample_rate: float
    active: bool
    bytes_scanned: int
    window_days: int
    revision: int
    created_at: int
    status: MeasureThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureThresholdStatus) -> bool:
        match self.status:
            case MeasureThresholdStatus.DRAFT:
                match next_:
                    case MeasureThresholdStatus.CLOSED:
                        return True
                return False
            case MeasureThresholdStatus.PENDING:
                return next_ == MeasureThresholdStatus.ACTIVE or next_ == MeasureThresholdStatus.SUSPENDED
            case MeasureThresholdStatus.ACTIVE:
                match next_:
                    case MeasureThresholdStatus.SUSPENDED:
                        return True
                return False
            case MeasureThresholdStatus.SUSPENDED:
                return next_ == MeasureThresholdStatus.CLOSED
        return False

    def move_to(self, next_: MeasureThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_value(self) -> float:
        return round(float(self.revision) - self.sample_rate, 2)

    def copy(self) -> MeasureThreshold:
        return MeasureThreshold(
            code=self.code,
            title=self.title,
            segment=self.segment,
            sample_rate=self.sample_rate,
            active=self.active,
            bytes_scanned=self.bytes_scanned,
            window_days=self.window_days,
            revision=self.revision,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_measure_threshold(code: str, title: str) -> MeasureThreshold:
    """Starts a measure threshold in status draft."""
    return MeasureThreshold(
        code=code,
        title=title,
        segment="",
        sample_rate=0.0,
        active=False,
        bytes_scanned=0,
        window_days=0,
        revision=0,
        created_at=0,
        status=MeasureThresholdStatus.DRAFT,
    )


class MeasureThresholdRule(Protocol):
    """A rule a measure threshold must pass. Check returns its problems, or none."""

    def check(self, item: MeasureThreshold) -> list[str]: ...


@dataclass
class MeasureThresholdBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: MeasureThreshold) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class MeasureThresholdRequiredCodeRule:
    message: str

    def check(self, item: MeasureThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureThresholdCodePrefixRule:
    prefix: str

    def check(self, item: MeasureThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureThresholdValidator:
    """Runs every rule of a measure threshold."""

    rules: list[MeasureThresholdRule]

    def validate(self, item: MeasureThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_threshold_validator() -> MeasureThresholdValidator:
    return MeasureThresholdValidator(
        rules=[MeasureThresholdBytesScannedRangeRule(min=80, max=1000), MeasureThresholdRequiredCodeRule(message="measure threshold needs an entry"), MeasureThresholdCodePrefixRule(prefix="Q")],
    )


class MeasureThresholdStore(Protocol):
    """Keeps measure thresholds by code."""

    def find(self, code: str) -> MeasureThreshold | None: ...

    def save(self, item: MeasureThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureThreshold]: ...


@dataclass
class MemoryMeasureThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureThreshold]
    order: list[str]

    def find(self, code: str) -> MeasureThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureThreshold) -> None:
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

    def list(self) -> list[MeasureThreshold]:
        out: list[MeasureThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_threshold_store() -> MeasureThresholdStore:
    return MemoryMeasureThresholdStore(items={}, order=[])


@dataclass
class CachedMeasureThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureThresholdStore
    entries: dict[str, MeasureThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureThreshold]:
        return self.inner.list()


def new_cached_measure_threshold_store(
    inner: MemoryMeasureThresholdStore,
    ttl: int,
    clock: Clock,
) -> MeasureThresholdStore:
    return CachedMeasureThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureThresholdQuery:
    """Selects measure thresholds. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureThreshold]) -> list[MeasureThreshold]:
        matched: list[MeasureThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_thresholds(store: MeasureThresholdStore, query: MeasureThresholdQuery) -> list[MeasureThreshold]:
    return query.apply(store.list())


class MeasureThresholdAdjuster(Protocol):
    """One step of the measure threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureThreshold, value: float) -> float: ...


@dataclass
class FlaggedMeasureThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMeasureThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredMeasureThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MeasureThresholdEngine:
    """Runs the measure threshold steps in order and keeps a trace of each."""

    steps: list[MeasureThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureThreshold) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_threshold_engine(flags: Registry) -> MeasureThresholdEngine:
    return MeasureThresholdEngine(
        steps=[FlaggedMeasureThresholdAdjuster(flags=flags, flag="measure-threshold-regional", percent=10.0), CapMeasureThresholdAdjuster(cap=7503.0), TieredMeasureThresholdAdjuster(bounds=[24.0, 3820.0, 6532.0, 8557.0], rates=[1.02, 0.84, 1.12, 0.98])],
        trace=[],
        floor=4.5,
        ceiling=89231.7,
    )


@dataclass
class MeasureThresholdView:
    """How screens and exports show a measure threshold."""

    code: str
    title: str
    segment: str
    sample_rate: str
    active: str
    bytes_scanned: str
    window_days: str
    revision: str
    created_at_text: str
    status_label: str


def to_measure_threshold_view(item: MeasureThreshold) -> MeasureThresholdView:
    return MeasureThresholdView(
        code=item.code,
        title=item.title,
        segment=item.segment,
        sample_rate=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        bytes_scanned=str(item.bytes_scanned),
        window_days=str(item.window_days),
        revision=str(item.revision),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_measure_threshold_views(items: list[MeasureThreshold]) -> list[MeasureThresholdView]:
    views: list[MeasureThresholdView] = []
    for item in items:
        views.append(to_measure_threshold_view(item))
    return views


def sum_measure_threshold_view(view: MeasureThresholdView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_window_days = int(view.window_days)
    return parsed_sample_rate + float(parsed_bytes_scanned) + float(parsed_window_days)


@dataclass
class MeasureThresholdService:
    """Moves measure thresholds through their life cycle and keeps a journal of what it did."""

    store: MeasureThresholdStore
    validator: MeasureThresholdValidator
    clock: Clock
    journal: list[str]
    engine: MeasureThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure threshold {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_measure_threshold_service(
    store: MeasureThresholdStore,
    clock: Clock,
    flags: Registry,
) -> MeasureThresholdService:
    return MeasureThresholdService(
        store=store,
        validator=default_measure_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_threshold_engine(flags),
    )


def measure_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def measure_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_measure_threshold_code(code: str) -> str:
    """Puts a measure threshold code in its canonical MT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MT-"):
        return clean
    return f"MT-{clean.replace(' ', '-')}"
