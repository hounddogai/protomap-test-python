"""Measure windows: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MeasureWindowStatus(StrEnum):
    """Where a measure window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MeasureWindow:
    """One measure window, with what the planners need to act on it."""

    code: str
    name: str
    priority: int
    duration_minutes: int
    archived: bool
    region: str
    ends_at: int
    rate: float
    updated_at: int
    budget: float
    status: MeasureWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureWindowStatus) -> bool:
        match self.status:
            case MeasureWindowStatus.REQUESTED:
                match next_:
                    case MeasureWindowStatus.EXPIRED:
                        return True
                return False
            case MeasureWindowStatus.GRANTED:
                return next_ == MeasureWindowStatus.REVOKED
            case MeasureWindowStatus.REVOKED:
                match next_:
                    case MeasureWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(self.rate - float(self.priority), 2)

    def copy(self) -> MeasureWindow:
        return MeasureWindow(
            code=self.code,
            name=self.name,
            priority=self.priority,
            duration_minutes=self.duration_minutes,
            archived=self.archived,
            region=self.region,
            ends_at=self.ends_at,
            rate=self.rate,
            updated_at=self.updated_at,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_measure_window(code: str, name: str) -> MeasureWindow:
    """Starts a measure window in status requested."""
    return MeasureWindow(
        code=code,
        name=name,
        priority=0,
        duration_minutes=0,
        archived=False,
        region="",
        ends_at=0,
        rate=0.0,
        updated_at=0,
        budget=0.0,
        status=MeasureWindowStatus.REQUESTED,
    )


class MeasureWindowRule(Protocol):
    """A rule a measure window must pass. Check returns its problems, or none."""

    def check(self, item: MeasureWindow) -> list[str]: ...


@dataclass
class MeasureWindowPriorityRangeRule:
    min: int
    max: int

    def check(self, item: MeasureWindow) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MeasureWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class MeasureWindowArchivedGuardRule:
    limit: int

    def check(self, item: MeasureWindow) -> list[str]:
        if item.archived and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while archived"]
        return []


@dataclass
class MeasureWindowValidator:
    """Runs every rule of a measure window."""

    rules: list[MeasureWindowRule]

    def validate(self, item: MeasureWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_window_validator() -> MeasureWindowValidator:
    return MeasureWindowValidator(
        rules=[MeasureWindowPriorityRangeRule(min=64, max=86400), MeasureWindowAllowedCodeRule(allowed=[]), MeasureWindowArchivedGuardRule(limit=16)],
    )


class MeasureWindowStore(Protocol):
    """Keeps measure windows by code."""

    def find(self, code: str) -> MeasureWindow | None: ...

    def save(self, item: MeasureWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureWindow]: ...


@dataclass
class MemoryMeasureWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureWindow]
    order: list[str]

    def find(self, code: str) -> MeasureWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureWindow) -> None:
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

    def list(self) -> list[MeasureWindow]:
        out: list[MeasureWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_window_store() -> MeasureWindowStore:
    return MemoryMeasureWindowStore(items={}, order=[])


@dataclass
class CachedMeasureWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureWindowStore
    entries: dict[str, MeasureWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureWindow]:
        return self.inner.list()


def new_cached_measure_window_store(inner: MemoryMeasureWindowStore, ttl: int, clock: Clock) -> MeasureWindowStore:
    return CachedMeasureWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureWindowQuery:
    """Selects measure windows. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureWindow]) -> list[MeasureWindow]:
        matched: list[MeasureWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_windows(store: MeasureWindowStore, query: MeasureWindowQuery) -> list[MeasureWindow]:
    return query.apply(store.list())


class MeasureWindowStep(Protocol):
    """One step of the measure window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureWindow, value: float) -> float: ...


@dataclass
class CapMeasureWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMeasureWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMeasureWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingMeasureWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionMeasureWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MeasureWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMeasureWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MeasureWindowEngine:
    """Runs the measure window steps in order and keeps a trace of each."""

    steps: list[MeasureWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureWindow) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_window_engine() -> MeasureWindowEngine:
    return MeasureWindowEngine(
        steps=[CapMeasureWindowAdjuster(cap=28158.0), PercentMeasureWindowAdjuster(percent=-9.0), MinimumMeasureWindowAdjuster(minimum=20.3), RoundingMeasureWindowAdjuster(step=1.0), RegionMeasureWindowAdjuster(factors={"retail": 1.08}), TieredMeasureWindowAdjuster(bounds=[2053.0, 3316.0], rates=[0.86, 0.83])],
        trace=[],
        floor=2.0,
        ceiling=98127.1,
    )


@dataclass
class MeasureWindowDesk:
    """Moves measure windows through their life cycle and keeps a journal of what it did."""

    store: MeasureWindowStore
    validator: MeasureWindowValidator
    clock: Clock
    journal: list[str]
    engine: MeasureWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure window {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure window {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_measure_window_desk(store: MeasureWindowStore, clock: Clock) -> MeasureWindowDesk:
    return MeasureWindowDesk(
        store=store,
        validator=default_measure_window_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_window_engine(),
    )


def normalize_measure_window_code(code: str) -> str:
    """Puts a measure window code in its canonical MW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MW-"):
        return clean
    return f"MW-{clean.replace(' ', '-')}"


def probe_measure_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def measure_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
