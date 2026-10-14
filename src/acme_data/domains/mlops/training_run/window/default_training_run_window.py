"""Default training run windows: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DefaultTrainingRunWindowStatus(StrEnum):
    """Where a default training run window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultTrainingRunWindow:
    """The record of a default training run window and its current status."""

    code: str
    label: str
    pinned: bool
    approved: bool
    expires_at: int
    status: DefaultTrainingRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTrainingRunWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultTrainingRunWindowStatus) -> bool:
        match self.status:
            case DefaultTrainingRunWindowStatus.NEW:
                match next_:
                    case DefaultTrainingRunWindowStatus.QUEUED | DefaultTrainingRunWindowStatus.DONE:
                        return True
                return False
            case DefaultTrainingRunWindowStatus.QUEUED:
                return next_ == DefaultTrainingRunWindowStatus.FAILED
            case DefaultTrainingRunWindowStatus.RUNNING:
                return next_ == DefaultTrainingRunWindowStatus.DONE or next_ == DefaultTrainingRunWindowStatus.FAILED
            case DefaultTrainingRunWindowStatus.DONE:
                return next_ == DefaultTrainingRunWindowStatus.FAILED
        return False

    def move_to(self, next_: DefaultTrainingRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default training run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> DefaultTrainingRunWindow:
        return DefaultTrainingRunWindow(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            approved=self.approved,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_training_run_window(code: str, label: str) -> DefaultTrainingRunWindow:
    """Starts a default training run window in status new."""
    return DefaultTrainingRunWindow(
        code=code,
        label=label,
        pinned=False,
        approved=False,
        expires_at=0,
        status=DefaultTrainingRunWindowStatus.NEW,
    )


class DefaultTrainingRunWindowRule(Protocol):
    """A rule a default training run window must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTrainingRunWindow) -> list[str]: ...


@dataclass
class DefaultTrainingRunWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultTrainingRunWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class DefaultTrainingRunWindowPinnedGuardRule:
    limit: int

    def check(self, item: DefaultTrainingRunWindow) -> list[str]:
        if item.pinned and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultTrainingRunWindowRequiredLabelRule:
    message: str

    def check(self, item: DefaultTrainingRunWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTrainingRunWindowCodeLengthRule:
    max_length: int

    def check(self, item: DefaultTrainingRunWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTrainingRunWindowExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultTrainingRunWindow) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class DefaultTrainingRunWindowValidator:
    """Runs every rule of a default training run window."""

    rules: list[DefaultTrainingRunWindowRule]

    def validate(self, item: DefaultTrainingRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTrainingRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTrainingRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_training_run_window_validator() -> DefaultTrainingRunWindowValidator:
    return DefaultTrainingRunWindowValidator(
        rules=[DefaultTrainingRunWindowAllowedLabelRule(allowed=["manual"]), DefaultTrainingRunWindowPinnedGuardRule(limit=64), DefaultTrainingRunWindowRequiredLabelRule(message="default training run window needs an entry"), DefaultTrainingRunWindowCodeLengthRule(max_length=32), DefaultTrainingRunWindowExpiresAtRangeRule(min=64, max=1000)],
    )


class DefaultTrainingRunWindowStore(Protocol):
    """Keeps default training run windows by code."""

    def find(self, code: str) -> DefaultTrainingRunWindow | None: ...

    def save(self, item: DefaultTrainingRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTrainingRunWindow]: ...


@dataclass
class MemoryDefaultTrainingRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTrainingRunWindow]
    order: list[str]

    def find(self, code: str) -> DefaultTrainingRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTrainingRunWindow) -> None:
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

    def list(self) -> list[DefaultTrainingRunWindow]:
        out: list[DefaultTrainingRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_training_run_window_store() -> DefaultTrainingRunWindowStore:
    return MemoryDefaultTrainingRunWindowStore(items={}, order=[])


@dataclass
class CachedDefaultTrainingRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTrainingRunWindowStore
    entries: dict[str, DefaultTrainingRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTrainingRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTrainingRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTrainingRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTrainingRunWindow]:
        return self.inner.list()


def new_cached_default_training_run_window_store(
    inner: MemoryDefaultTrainingRunWindowStore,
    ttl: int,
    clock: Clock,
) -> DefaultTrainingRunWindowStore:
    return CachedDefaultTrainingRunWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTrainingRunWindowQuery:
    """Selects default training run windows. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTrainingRunWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTrainingRunWindow]) -> list[DefaultTrainingRunWindow]:
        matched: list[DefaultTrainingRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_training_run_windows(
    store: DefaultTrainingRunWindowStore,
    query: DefaultTrainingRunWindowQuery,
) -> list[DefaultTrainingRunWindow]:
    return query.apply(store.list())


class DefaultTrainingRunWindowStep(Protocol):
    """One step of the default training run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTrainingRunWindow, value: float) -> float: ...


@dataclass
class LabelDefaultTrainingRunWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultTrainingRunWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultTrainingRunWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultTrainingRunWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultTrainingRunWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultTrainingRunWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultTrainingRunWindowExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: DefaultTrainingRunWindow, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedDefaultTrainingRunWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultTrainingRunWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultTrainingRunWindowEngine:
    """Runs the default training run window steps in order and keeps a trace of each."""

    steps: list[DefaultTrainingRunWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultTrainingRunWindow) -> float:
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

    def evaluate_all(self, items: list[DefaultTrainingRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_training_run_window_engine(flags: Registry) -> DefaultTrainingRunWindowEngine:
    return DefaultTrainingRunWindowEngine(
        steps=[LabelDefaultTrainingRunWindowAdjuster(factors={"east": 1.32, "north": 1.04}), CapDefaultTrainingRunWindowAdjuster(cap=16109.0), PercentDefaultTrainingRunWindowAdjuster(percent=13.2), DefaultTrainingRunWindowExpiresAtOffsetAdjuster(weight=1.08), FlaggedDefaultTrainingRunWindowAdjuster(flags=flags, flag="default-training-run-window-scheduled", percent=1.2)],
        trace=[],
        floor=1.2,
        ceiling=88853.7,
    )


def default_training_run_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36432.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36432.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_training_run_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def default_training_run_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
