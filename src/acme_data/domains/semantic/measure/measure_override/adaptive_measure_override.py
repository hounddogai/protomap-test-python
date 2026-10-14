"""Adaptive measure overrides: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveMeasureOverrideStatus(StrEnum):
    """Where a adaptive measure override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveMeasureOverride:
    """A adaptive measure override as the measure team keeps it."""

    code: str
    name: str
    retries: int
    source: str
    grace_days: int
    summary: str
    threshold: float
    status: AdaptiveMeasureOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMeasureOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMeasureOverrideStatus) -> bool:
        match self.status:
            case AdaptiveMeasureOverrideStatus.REQUESTED:
                match next_:
                    case AdaptiveMeasureOverrideStatus.REVOKED:
                        return True
                return False
            case AdaptiveMeasureOverrideStatus.GRANTED:
                match next_:
                    case AdaptiveMeasureOverrideStatus.REVOKED:
                        return True
                return False
            case AdaptiveMeasureOverrideStatus.REVOKED:
                match next_:
                    case AdaptiveMeasureOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveMeasureOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive measure override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive measure override'} {self.code}"

    def net_value(self) -> float:
        return round(self.threshold + float(self.retries), 2)

    def copy(self) -> AdaptiveMeasureOverride:
        return AdaptiveMeasureOverride(
            code=self.code,
            name=self.name,
            retries=self.retries,
            source=self.source,
            grace_days=self.grace_days,
            summary=self.summary,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_measure_override(code: str, name: str) -> AdaptiveMeasureOverride:
    """Starts a adaptive measure override in status requested."""
    return AdaptiveMeasureOverride(
        code=code,
        name=name,
        retries=0,
        source="",
        grace_days=0,
        summary="",
        threshold=0.0,
        status=AdaptiveMeasureOverrideStatus.REQUESTED,
    )


class AdaptiveMeasureOverrideRule(Protocol):
    """A rule a adaptive measure override must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMeasureOverride) -> list[str]: ...


@dataclass
class AdaptiveMeasureOverrideThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveMeasureOverride) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveMeasureOverrideRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveMeasureOverride) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveMeasureOverrideCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveMeasureOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveMeasureOverrideRequiredSourceRule:
    message: str

    def check(self, item: AdaptiveMeasureOverride) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMeasureOverrideNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveMeasureOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMeasureOverrideValidator:
    """Runs every rule of a adaptive measure override."""

    rules: list[AdaptiveMeasureOverrideRule]

    def validate(self, item: AdaptiveMeasureOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveMeasureOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMeasureOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_measure_override_validator() -> AdaptiveMeasureOverrideValidator:
    return AdaptiveMeasureOverrideValidator(
        rules=[AdaptiveMeasureOverrideThresholdRangeRule(min=6.7, max=2441.0), AdaptiveMeasureOverrideRetriesRangeRule(min=80, max=3600), AdaptiveMeasureOverrideCodePrefixRule(prefix="ACM"), AdaptiveMeasureOverrideRequiredSourceRule(message="adaptive measure override needs a value"), AdaptiveMeasureOverrideNameLengthRule(max_length=64)],
    )


class AdaptiveMeasureOverrideStore(Protocol):
    """Keeps adaptive measure overrides by code."""

    def find(self, code: str) -> AdaptiveMeasureOverride | None: ...

    def save(self, item: AdaptiveMeasureOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMeasureOverride]: ...


@dataclass
class MemoryAdaptiveMeasureOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMeasureOverride]
    order: list[str]

    def find(self, code: str) -> AdaptiveMeasureOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMeasureOverride) -> None:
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

    def list(self) -> list[AdaptiveMeasureOverride]:
        out: list[AdaptiveMeasureOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_measure_override_store() -> AdaptiveMeasureOverrideStore:
    return MemoryAdaptiveMeasureOverrideStore(items={}, order=[])


@dataclass
class CachedAdaptiveMeasureOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMeasureOverrideStore
    entries: dict[str, AdaptiveMeasureOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMeasureOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMeasureOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMeasureOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMeasureOverride]:
        return self.inner.list()


def new_cached_adaptive_measure_override_store(
    inner: MemoryAdaptiveMeasureOverrideStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMeasureOverrideStore:
    return CachedAdaptiveMeasureOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMeasureOverrideQuery:
    """Selects adaptive measure overrides. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMeasureOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMeasureOverride]) -> list[AdaptiveMeasureOverride]:
        matched: list[AdaptiveMeasureOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_measure_overrides(
    store: AdaptiveMeasureOverrideStore,
    query: AdaptiveMeasureOverrideQuery,
) -> list[AdaptiveMeasureOverride]:
    return query.apply(store.list())


class AdaptiveMeasureOverrideAdjuster(Protocol):
    """One step of the adaptive measure override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMeasureOverride, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveMeasureOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveMeasureOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveMeasureOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveMeasureOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveMeasureOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveMeasureOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveMeasureOverrideEngine:
    """Runs the adaptive measure override steps in order and keeps a trace of each."""

    steps: list[AdaptiveMeasureOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveMeasureOverride) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveMeasureOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_measure_override_engine(flags: Registry) -> AdaptiveMeasureOverrideEngine:
    return AdaptiveMeasureOverrideEngine(
        steps=[FlaggedAdaptiveMeasureOverrideAdjuster(flags=flags, flag="adaptive-measure-override-capped", percent=-4.4), RoundingAdaptiveMeasureOverrideAdjuster(step=0.5), TieredAdaptiveMeasureOverrideAdjuster(bounds=[6746.0, 8610.0], rates=[1.12, 0.82])],
        trace=[],
        floor=4.6,
        ceiling=76248.1,
    )


@dataclass
class AdaptiveMeasureOverrideManager:
    """Moves adaptive measure overrides through their life cycle and keeps a journal of what it did."""

    store: AdaptiveMeasureOverrideStore
    validator: AdaptiveMeasureOverrideValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveMeasureOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure override {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveMeasureOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveMeasureOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure override {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_adaptive_measure_override_manager(
    store: AdaptiveMeasureOverrideStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveMeasureOverrideManager:
    return AdaptiveMeasureOverrideManager(
        store=store,
        validator=default_adaptive_measure_override_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_measure_override_engine(flags),
    )


def adaptive_measure_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_measure_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
