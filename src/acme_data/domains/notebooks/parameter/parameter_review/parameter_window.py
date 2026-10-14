"""Parameter windows: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ParameterWindowStatus(StrEnum):
    """Where a parameter window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterWindow:
    """The record of a parameter window and its current status."""

    code: str
    title: str
    bytes_scanned: int
    attempts: int
    partition: str
    status: ParameterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterWindowStatus) -> bool:
        match self.status:
            case ParameterWindowStatus.DRAFT:
                return next_ == ParameterWindowStatus.SUSPENDED
            case ParameterWindowStatus.PENDING:
                match next_:
                    case ParameterWindowStatus.SUSPENDED:
                        return True
                return False
            case ParameterWindowStatus.ACTIVE:
                return next_ == ParameterWindowStatus.SUSPENDED or next_ == ParameterWindowStatus.CLOSED
            case ParameterWindowStatus.SUSPENDED:
                return next_ == ParameterWindowStatus.CLOSED
        return False

    def move_to(self, next_: ParameterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'parameter window'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) * float(self.attempts), 2)

    def copy(self) -> ParameterWindow:
        return ParameterWindow(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_window(code: str, title: str) -> ParameterWindow:
    """Starts a parameter window in status draft."""
    return ParameterWindow(
        code=code,
        title=title,
        bytes_scanned=0,
        attempts=0,
        partition="",
        status=ParameterWindowStatus.DRAFT,
    )


class ParameterWindowRule(Protocol):
    """A rule a parameter window must pass. Check returns its problems, or none."""

    def check(self, item: ParameterWindow) -> list[str]: ...


@dataclass
class ParameterWindowCodePrefixRule:
    prefix: str

    def check(self, item: ParameterWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ParameterWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ParameterWindowRequiredPartitionRule:
    message: str

    def check(self, item: ParameterWindow) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterWindowPartitionLengthRule:
    max_length: int

    def check(self, item: ParameterWindow) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterWindowAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ParameterWindow) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterWindowValidator:
    """Runs every rule of a parameter window."""

    rules: list[ParameterWindowRule]

    def validate(self, item: ParameterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_window_validator() -> ParameterWindowValidator:
    return ParameterWindowValidator(
        rules=[ParameterWindowCodePrefixRule(prefix="ACM"), ParameterWindowAllowedCodeRule(allowed=["strict"]), ParameterWindowRequiredPartitionRule(message="parameter window needs this field"), ParameterWindowPartitionLengthRule(max_length=120), ParameterWindowAttemptsRangeRule(min=32, max=1000)],
    )


class ParameterWindowStore(Protocol):
    """Keeps parameter windows by code."""

    def find(self, code: str) -> ParameterWindow | None: ...

    def save(self, item: ParameterWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterWindow]: ...


@dataclass
class MemoryParameterWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterWindow]
    order: list[str]

    def find(self, code: str) -> ParameterWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterWindow) -> None:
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

    def list(self) -> list[ParameterWindow]:
        out: list[ParameterWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_window_store() -> ParameterWindowStore:
    return MemoryParameterWindowStore(items={}, order=[])


@dataclass
class CachedParameterWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterWindowStore
    entries: dict[str, ParameterWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterWindow]:
        return self.inner.list()


def new_cached_parameter_window_store(
    inner: MemoryParameterWindowStore,
    ttl: int,
    clock: Clock,
) -> ParameterWindowStore:
    return CachedParameterWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterWindowQuery:
    """Selects parameter windows. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterWindow]) -> list[ParameterWindow]:
        matched: list[ParameterWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_windows(store: ParameterWindowStore, query: ParameterWindowQuery) -> list[ParameterWindow]:
    return query.apply(store.list())


class ParameterWindowModifier(Protocol):
    """One step of the parameter window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterWindow, value: float) -> float: ...


@dataclass
class FlaggedParameterWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingParameterWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumParameterWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentParameterWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapParameterWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterWindowEngine:
    """Runs the parameter window steps in order and keeps a trace of each."""

    steps: list[ParameterWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterWindow) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ParameterWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_window_engine(flags: Registry) -> ParameterWindowEngine:
    return ParameterWindowEngine(
        steps=[FlaggedParameterWindowAdjuster(flags=flags, flag="parameter-window-primary", percent=6.7), RoundingParameterWindowAdjuster(step=0.25), MinimumParameterWindowAdjuster(minimum=10.5), PercentParameterWindowAdjuster(percent=-19.4), TieredParameterWindowAdjuster(bounds=[915.0, 8726.0], rates=[1.16, 0.96]), CapParameterWindowAdjuster(cap=16841.0)],
        trace=[],
        floor=1.1,
        ceiling=29384.5,
    )


def merge_parameter_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_parameter_window_code(code: str) -> str:
    """Puts a parameter window code in its canonical PW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PW-"):
        return clean
    return f"PW-{clean.replace(' ', '-')}"


def parameter_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
