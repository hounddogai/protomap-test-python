"""Weighted guardrail windows: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedGuardrailWindowStatus(StrEnum):
    """Where a weighted guardrail window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedGuardrailWindow:
    """A weighted guardrail window. Its code is unique within a tenant."""

    code: str
    title: str
    schema_version: int
    name: str
    grace_days: int
    ceiling: float
    bytes_scanned: int
    segment: str
    status: WeightedGuardrailWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailWindowStatus) -> bool:
        match self.status:
            case WeightedGuardrailWindowStatus.REQUESTED:
                match next_:
                    case WeightedGuardrailWindowStatus.GRANTED | WeightedGuardrailWindowStatus.REVOKED:
                        return True
                return False
            case WeightedGuardrailWindowStatus.GRANTED:
                match next_:
                    case WeightedGuardrailWindowStatus.REVOKED:
                        return True
                return False
            case WeightedGuardrailWindowStatus.REVOKED:
                match next_:
                    case WeightedGuardrailWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedGuardrailWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted guardrail window'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.schema_version) - float(self.bytes_scanned), 2)

    def copy(self) -> WeightedGuardrailWindow:
        return WeightedGuardrailWindow(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            name=self.name,
            grace_days=self.grace_days,
            ceiling=self.ceiling,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_guardrail_window(code: str, title: str) -> WeightedGuardrailWindow:
    """Starts a weighted guardrail window in status requested."""
    return WeightedGuardrailWindow(
        code=code,
        title=title,
        schema_version=0,
        name="",
        grace_days=0,
        ceiling=0.0,
        bytes_scanned=0,
        segment="",
        status=WeightedGuardrailWindowStatus.REQUESTED,
    )


class WeightedGuardrailWindowRule(Protocol):
    """A rule a weighted guardrail window must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGuardrailWindow) -> list[str]: ...


@dataclass
class WeightedGuardrailWindowSegmentLengthRule:
    max_length: int

    def check(self, item: WeightedGuardrailWindow) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedGuardrailWindowRequiredNameRule:
    message: str

    def check(self, item: WeightedGuardrailWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailWindowCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedGuardrailWindow) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class WeightedGuardrailWindowRequiredSegmentRule:
    message: str

    def check(self, item: WeightedGuardrailWindow) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailWindowCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGuardrailWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGuardrailWindowValidator:
    """Runs every rule of a weighted guardrail window."""

    rules: list[WeightedGuardrailWindowRule]

    def validate(self, item: WeightedGuardrailWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGuardrailWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGuardrailWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_guardrail_window_validator() -> WeightedGuardrailWindowValidator:
    return WeightedGuardrailWindowValidator(
        rules=[WeightedGuardrailWindowSegmentLengthRule(max_length=120), WeightedGuardrailWindowRequiredNameRule(message="weighted guardrail window needs an entry"), WeightedGuardrailWindowCeilingRangeRule(min=5.4, max=121.6), WeightedGuardrailWindowRequiredSegmentRule(message="weighted guardrail window needs a value"), WeightedGuardrailWindowCodePrefixRule(prefix="REF")],
    )


class WeightedGuardrailWindowStore(Protocol):
    """Keeps weighted guardrail windows by code."""

    def find(self, code: str) -> WeightedGuardrailWindow | None: ...

    def save(self, item: WeightedGuardrailWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGuardrailWindow]: ...


@dataclass
class MemoryWeightedGuardrailWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGuardrailWindow]
    order: list[str]

    def find(self, code: str) -> WeightedGuardrailWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGuardrailWindow) -> None:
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

    def list(self) -> list[WeightedGuardrailWindow]:
        out: list[WeightedGuardrailWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_guardrail_window_store() -> WeightedGuardrailWindowStore:
    return MemoryWeightedGuardrailWindowStore(items={}, order=[])


@dataclass
class CachedWeightedGuardrailWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGuardrailWindowStore
    entries: dict[str, WeightedGuardrailWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGuardrailWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGuardrailWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGuardrailWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGuardrailWindow]:
        return self.inner.list()


def new_cached_weighted_guardrail_window_store(
    inner: MemoryWeightedGuardrailWindowStore,
    ttl: int,
    clock: Clock,
) -> WeightedGuardrailWindowStore:
    return CachedWeightedGuardrailWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGuardrailWindowQuery:
    """Selects weighted guardrail windows. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGuardrailWindow) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGuardrailWindow]) -> list[WeightedGuardrailWindow]:
        matched: list[WeightedGuardrailWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_guardrail_windows(
    store: WeightedGuardrailWindowStore,
    query: WeightedGuardrailWindowQuery,
) -> list[WeightedGuardrailWindow]:
    return query.apply(store.list())


class WeightedGuardrailWindowModifier(Protocol):
    """One step of the weighted guardrail window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGuardrailWindow, value: float) -> float: ...


@dataclass
class RoundingWeightedGuardrailWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedGuardrailWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentWeightedGuardrailWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: WeightedGuardrailWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedGuardrailWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedGuardrailWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedGuardrailWindowEngine:
    """Runs the weighted guardrail window steps in order and keeps a trace of each."""

    steps: list[WeightedGuardrailWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedGuardrailWindow) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedGuardrailWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_guardrail_window_engine() -> WeightedGuardrailWindowEngine:
    return WeightedGuardrailWindowEngine(
        steps=[RoundingWeightedGuardrailWindowAdjuster(step=0.05), SegmentWeightedGuardrailWindowAdjuster(factors={"north": 1.24}), PercentWeightedGuardrailWindowAdjuster(percent=14.3)],
        trace=[],
        floor=4.5,
        ceiling=20909.2,
    )


def probe_weighted_guardrail_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-guardrail-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_weighted_guardrail_window(score: float) -> str:
    """Names the band a weighted guardrail window score falls in."""
    if score < 30.0:
        return "high"
    if score < 35.9:
        return "ok"
    if score < 75.2:
        return "elevated"
    if score < 90.6:
        return "watch"
    return "minimal"
