"""Global replay cycles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalReplayCycleStatus(StrEnum):
    """Where a global replay cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalReplayCycle:
    """One global replay cycle, with what the planners need to act on it."""

    code: str
    name: str
    phone: str
    score: float
    threshold: float
    column: str
    updated_at: int
    status: GlobalReplayCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalReplayCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalReplayCycleStatus) -> bool:
        match self.status:
            case GlobalReplayCycleStatus.OPEN:
                match next_:
                    case GlobalReplayCycleStatus.IN_REVIEW | GlobalReplayCycleStatus.RESOLVED:
                        return True
                return False
            case GlobalReplayCycleStatus.IN_REVIEW:
                return next_ == GlobalReplayCycleStatus.RESOLVED or next_ == GlobalReplayCycleStatus.ARCHIVED
            case GlobalReplayCycleStatus.RESOLVED:
                return next_ == GlobalReplayCycleStatus.REOPENED or next_ == GlobalReplayCycleStatus.ARCHIVED
            case GlobalReplayCycleStatus.REOPENED:
                return next_ == GlobalReplayCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalReplayCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global replay cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'global replay cycle'} {self.code}"

    def projected_total(self) -> float:
        return round(self.score + self.threshold, 2)

    def copy(self) -> GlobalReplayCycle:
        return GlobalReplayCycle(
            code=self.code,
            name=self.name,
            phone=self.phone,
            score=self.score,
            threshold=self.threshold,
            column=self.column,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_replay_cycle(code: str, name: str) -> GlobalReplayCycle:
    """Starts a global replay cycle in status open."""
    return GlobalReplayCycle(
        code=code,
        name=name,
        phone="",
        score=0.0,
        threshold=0.0,
        column="",
        updated_at=0,
        status=GlobalReplayCycleStatus.OPEN,
    )


class GlobalReplayCycleRule(Protocol):
    """A rule a global replay cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalReplayCycle) -> list[str]: ...


@dataclass
class GlobalReplayCycleCodeLengthRule:
    max_length: int

    def check(self, item: GlobalReplayCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalReplayCycleCodePrefixRule:
    prefix: str

    def check(self, item: GlobalReplayCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalReplayCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalReplayCycle) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class GlobalReplayCycleNameLengthRule:
    max_length: int

    def check(self, item: GlobalReplayCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalReplayCycleValidator:
    """Runs every rule of a global replay cycle."""

    rules: list[GlobalReplayCycleRule]

    def validate(self, item: GlobalReplayCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalReplayCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalReplayCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_replay_cycle_validator() -> GlobalReplayCycleValidator:
    return GlobalReplayCycleValidator(
        rules=[GlobalReplayCycleCodeLengthRule(max_length=16), GlobalReplayCycleCodePrefixRule(prefix="Q"), GlobalReplayCycleScoreRangeRule(min=5.7, max=4947.7), GlobalReplayCycleNameLengthRule(max_length=86400)],
    )


class GlobalReplayCycleStore(Protocol):
    """Keeps global replay cycles by code."""

    def find(self, code: str) -> GlobalReplayCycle | None: ...

    def save(self, item: GlobalReplayCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalReplayCycle]: ...


@dataclass
class MemoryGlobalReplayCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalReplayCycle]
    order: list[str]

    def find(self, code: str) -> GlobalReplayCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalReplayCycle) -> None:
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

    def list(self) -> list[GlobalReplayCycle]:
        out: list[GlobalReplayCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_replay_cycle_store() -> GlobalReplayCycleStore:
    return MemoryGlobalReplayCycleStore(items={}, order=[])


@dataclass
class CachedGlobalReplayCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalReplayCycleStore
    entries: dict[str, GlobalReplayCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalReplayCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalReplayCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalReplayCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalReplayCycle]:
        return self.inner.list()


def new_cached_global_replay_cycle_store(
    inner: MemoryGlobalReplayCycleStore,
    ttl: int,
    clock: Clock,
) -> GlobalReplayCycleStore:
    return CachedGlobalReplayCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalReplayCycleQuery:
    """Selects global replay cycles. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalReplayCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalReplayCycle]) -> list[GlobalReplayCycle]:
        matched: list[GlobalReplayCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_replay_cycles(
    store: GlobalReplayCycleStore,
    query: GlobalReplayCycleQuery,
) -> list[GlobalReplayCycle]:
    return query.apply(store.list())


class GlobalReplayCycleFactor(Protocol):
    """One step of the global replay cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalReplayCycle, value: float) -> float: ...


@dataclass
class CapGlobalReplayCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalReplayCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalReplayCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalReplayCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameGlobalReplayCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalReplayCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalReplayCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalReplayCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalReplayCycleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: GlobalReplayCycle, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class GlobalReplayCycleEngine:
    """Runs the global replay cycle steps in order and keeps a trace of each."""

    steps: list[GlobalReplayCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalReplayCycle) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalReplayCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_replay_cycle_engine() -> GlobalReplayCycleEngine:
    return GlobalReplayCycleEngine(
        steps=[CapGlobalReplayCycleAdjuster(cap=44185.0), TieredGlobalReplayCycleAdjuster(bounds=[3133.0, 8272.0, 8838.0], rates=[0.97, 0.87, 0.89]), NameGlobalReplayCycleAdjuster(factors={"online": 1.28}), RoundingGlobalReplayCycleAdjuster(step=5.0), GlobalReplayCycleThresholdOffsetAdjuster(weight=0.99)],
        trace=[],
        floor=2.7,
        ceiling=72001.4,
    )


@dataclass
class GlobalReplayCycleView:
    """How screens and exports show a global replay cycle."""

    code: str
    name_text: str
    phone: str
    score: str
    threshold: str
    column: str
    updated_at_text: str
    status_label: str


def to_global_replay_cycle_view(item: GlobalReplayCycle) -> GlobalReplayCycleView:
    return GlobalReplayCycleView(
        code=truncate(item.code, 64),
        name_text=item.name,
        phone=truncate(item.phone, 80),
        score=format(item.score, ".2f"),
        threshold=format(item.threshold, ".2f"),
        column=item.column,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_replay_cycle_views(items: list[GlobalReplayCycle]) -> list[GlobalReplayCycleView]:
    views: list[GlobalReplayCycleView] = []
    for item in items:
        views.append(to_global_replay_cycle_view(item))
    return views


def sum_global_replay_cycle_view(view: GlobalReplayCycleView) -> float:
    parsed_score = float(view.score)
    parsed_threshold = float(view.threshold)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_score + parsed_threshold + float(parsed_updated_at)


def global_replay_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96226.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96226.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_replay_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-replay-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_replay_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
