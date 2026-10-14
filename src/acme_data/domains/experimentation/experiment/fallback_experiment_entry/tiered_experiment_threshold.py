"""Tiered experiment thresholds: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class TieredExperimentThresholdStatus(StrEnum):
    """Where a tiered experiment threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredExperimentThreshold:
    """A tiered experiment threshold. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    approved: bool
    starts_at: int
    name: str
    status: TieredExperimentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExperimentThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredExperimentThresholdStatus) -> bool:
        match self.status:
            case TieredExperimentThresholdStatus.IDLE:
                return next_ == TieredExperimentThresholdStatus.WARMING or next_ == TieredExperimentThresholdStatus.STOPPED
            case TieredExperimentThresholdStatus.WARMING:
                return next_ == TieredExperimentThresholdStatus.READY or next_ == TieredExperimentThresholdStatus.STOPPED
            case TieredExperimentThresholdStatus.READY:
                match next_:
                    case TieredExperimentThresholdStatus.DRAINING | TieredExperimentThresholdStatus.STOPPED:
                        return True
                return False
            case TieredExperimentThresholdStatus.DRAINING:
                return next_ == TieredExperimentThresholdStatus.STOPPED
        return False

    def move_to(self, next_: TieredExperimentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered experiment threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered experiment threshold'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) + float(self.limit), 2)

    def copy(self) -> TieredExperimentThreshold:
        return TieredExperimentThreshold(
            code=self.code,
            title=self.title,
            limit=self.limit,
            approved=self.approved,
            starts_at=self.starts_at,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_experiment_threshold(code: str, title: str) -> TieredExperimentThreshold:
    """Starts a tiered experiment threshold in status idle."""
    return TieredExperimentThreshold(
        code=code,
        title=title,
        limit=0,
        approved=False,
        starts_at=0,
        name="",
        status=TieredExperimentThresholdStatus.IDLE,
    )


class TieredExperimentThresholdRule(Protocol):
    """A rule a tiered experiment threshold must pass. Check returns its problems, or none."""

    def check(self, item: TieredExperimentThreshold) -> list[str]: ...


@dataclass
class TieredExperimentThresholdRequiredCodeRule:
    message: str

    def check(self, item: TieredExperimentThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExperimentThresholdLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredExperimentThreshold) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredExperimentThresholdCodePrefixRule:
    prefix: str

    def check(self, item: TieredExperimentThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredExperimentThresholdTitleLengthRule:
    max_length: int

    def check(self, item: TieredExperimentThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExperimentThresholdValidator:
    """Runs every rule of a tiered experiment threshold."""

    rules: list[TieredExperimentThresholdRule]

    def validate(self, item: TieredExperimentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredExperimentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExperimentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_experiment_threshold_validator() -> TieredExperimentThresholdValidator:
    return TieredExperimentThresholdValidator(
        rules=[TieredExperimentThresholdRequiredCodeRule(message="tiered experiment threshold needs an entry"), TieredExperimentThresholdLimitRangeRule(min=120, max=86400), TieredExperimentThresholdCodePrefixRule(prefix="X"), TieredExperimentThresholdTitleLengthRule(max_length=64)],
    )


class TieredExperimentThresholdStore(Protocol):
    """Keeps tiered experiment thresholds by code."""

    def find(self, code: str) -> TieredExperimentThreshold | None: ...

    def save(self, item: TieredExperimentThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExperimentThreshold]: ...


@dataclass
class MemoryTieredExperimentThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExperimentThreshold]
    order: list[str]

    def find(self, code: str) -> TieredExperimentThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExperimentThreshold) -> None:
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

    def list(self) -> list[TieredExperimentThreshold]:
        out: list[TieredExperimentThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_experiment_threshold_store() -> TieredExperimentThresholdStore:
    return MemoryTieredExperimentThresholdStore(items={}, order=[])


@dataclass
class CachedTieredExperimentThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExperimentThresholdStore
    entries: dict[str, TieredExperimentThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExperimentThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExperimentThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExperimentThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExperimentThreshold]:
        return self.inner.list()


def new_cached_tiered_experiment_threshold_store(
    inner: MemoryTieredExperimentThresholdStore,
    ttl: int,
    clock: Clock,
) -> TieredExperimentThresholdStore:
    return CachedTieredExperimentThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExperimentThresholdQuery:
    """Selects tiered experiment thresholds. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExperimentThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExperimentThreshold]) -> list[TieredExperimentThreshold]:
        matched: list[TieredExperimentThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_experiment_thresholds(
    store: TieredExperimentThresholdStore,
    query: TieredExperimentThresholdQuery,
) -> list[TieredExperimentThreshold]:
    return query.apply(store.list())


class TieredExperimentThresholdFactor(Protocol):
    """One step of the tiered experiment threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExperimentThreshold, value: float) -> float: ...


@dataclass
class CapTieredExperimentThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredExperimentThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredExperimentThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredExperimentThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredExperimentThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredExperimentThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredExperimentThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredExperimentThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredExperimentThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredExperimentThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredExperimentThresholdLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: TieredExperimentThreshold, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TieredExperimentThresholdEngine:
    """Runs the tiered experiment threshold steps in order and keeps a trace of each."""

    steps: list[TieredExperimentThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredExperimentThreshold) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExperimentThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_experiment_threshold_engine(flags: Registry) -> TieredExperimentThresholdEngine:
    return TieredExperimentThresholdEngine(
        steps=[CapTieredExperimentThresholdAdjuster(cap=44653.0), PercentTieredExperimentThresholdAdjuster(percent=19.0), FlaggedTieredExperimentThresholdAdjuster(flags=flags, flag="tiered-experiment-threshold-weighted", percent=4.1), RoundingTieredExperimentThresholdAdjuster(step=0.1), TieredTieredExperimentThresholdAdjuster(bounds=[1004.0, 7587.0, 7970.0], rates=[0.82, 1.09, 0.89]), TieredExperimentThresholdLimitOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=4.1,
        ceiling=49979.7,
    )


@dataclass
class TieredExperimentThresholdService:
    """Moves tiered experiment thresholds through their life cycle and keeps a journal of what it did."""

    store: TieredExperimentThresholdStore
    validator: TieredExperimentThresholdValidator
    clock: Clock
    journal: list[str]
    engine: TieredExperimentThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered experiment threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredExperimentThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered experiment threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredExperimentThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered experiment threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_experiment_threshold_service(
    store: TieredExperimentThresholdStore,
    clock: Clock,
    flags: Registry,
) -> TieredExperimentThresholdService:
    return TieredExperimentThresholdService(
        store=store,
        validator=default_tiered_experiment_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_experiment_threshold_engine(flags),
    )


def normalize_tiered_experiment_threshold_code(code: str) -> str:
    """Puts a tiered experiment threshold code in its canonical TET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TET-"):
        return clean
    return f"TET-{clean.replace(' ', '-')}"


def tiered_experiment_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_experiment_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
