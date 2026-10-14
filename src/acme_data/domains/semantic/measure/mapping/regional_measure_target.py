"""Regional measure targets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RegionalMeasureTargetStatus(StrEnum):
    """Where a regional measure target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalMeasureTarget:
    """One regional measure target, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    ceiling: float
    tags: list[str]
    locale: str
    status: RegionalMeasureTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMeasureTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalMeasureTargetStatus) -> bool:
        match self.status:
            case RegionalMeasureTargetStatus.REQUESTED:
                return next_ == RegionalMeasureTargetStatus.REVOKED
            case RegionalMeasureTargetStatus.GRANTED:
                match next_:
                    case RegionalMeasureTargetStatus.EXPIRED:
                        return True
                return False
            case RegionalMeasureTargetStatus.REVOKED:
                match next_:
                    case RegionalMeasureTargetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalMeasureTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional measure target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.batch_size) + self.ceiling, 2)

    def copy(self) -> RegionalMeasureTarget:
        return RegionalMeasureTarget(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            tags=self.tags,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_measure_target(code: str, name: str) -> RegionalMeasureTarget:
    """Starts a regional measure target in status requested."""
    return RegionalMeasureTarget(
        code=code,
        name=name,
        batch_size=0,
        ceiling=0.0,
        tags=[],
        locale="",
        status=RegionalMeasureTargetStatus.REQUESTED,
    )


class RegionalMeasureTargetRule(Protocol):
    """A rule a regional measure target must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMeasureTarget) -> list[str]: ...


@dataclass
class RegionalMeasureTargetAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalMeasureTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class RegionalMeasureTargetNameLengthRule:
    max_length: int

    def check(self, item: RegionalMeasureTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMeasureTargetLocaleLengthRule:
    max_length: int

    def check(self, item: RegionalMeasureTarget) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMeasureTargetValidator:
    """Runs every rule of a regional measure target."""

    rules: list[RegionalMeasureTargetRule]

    def validate(self, item: RegionalMeasureTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMeasureTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMeasureTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_measure_target_validator() -> RegionalMeasureTargetValidator:
    return RegionalMeasureTargetValidator(
        rules=[RegionalMeasureTargetAllowedNameRule(allowed=["regional", "default", "weighted"]), RegionalMeasureTargetNameLengthRule(max_length=255), RegionalMeasureTargetLocaleLengthRule(max_length=80)],
    )


class RegionalMeasureTargetStore(Protocol):
    """Keeps regional measure targets by code."""

    def find(self, code: str) -> RegionalMeasureTarget | None: ...

    def save(self, item: RegionalMeasureTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMeasureTarget]: ...


@dataclass
class MemoryRegionalMeasureTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMeasureTarget]
    order: list[str]

    def find(self, code: str) -> RegionalMeasureTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMeasureTarget) -> None:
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

    def list(self) -> list[RegionalMeasureTarget]:
        out: list[RegionalMeasureTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_measure_target_store() -> RegionalMeasureTargetStore:
    return MemoryRegionalMeasureTargetStore(items={}, order=[])


@dataclass
class CachedRegionalMeasureTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMeasureTargetStore
    entries: dict[str, RegionalMeasureTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMeasureTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMeasureTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMeasureTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMeasureTarget]:
        return self.inner.list()


def new_cached_regional_measure_target_store(
    inner: MemoryRegionalMeasureTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalMeasureTargetStore:
    return CachedRegionalMeasureTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMeasureTargetQuery:
    """Selects regional measure targets. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMeasureTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMeasureTarget]) -> list[RegionalMeasureTarget]:
        matched: list[RegionalMeasureTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_measure_targets(
    store: RegionalMeasureTargetStore,
    query: RegionalMeasureTargetQuery,
) -> list[RegionalMeasureTarget]:
    return query.apply(store.list())


class RegionalMeasureTargetStep(Protocol):
    """One step of the regional measure target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMeasureTarget, value: float) -> float: ...


@dataclass
class FlaggedRegionalMeasureTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalMeasureTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalMeasureTargetBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: RegionalMeasureTarget, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentRegionalMeasureTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalMeasureTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalMeasureTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMeasureTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalMeasureTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalMeasureTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleRegionalMeasureTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalMeasureTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalMeasureTargetEngine:
    """Runs the regional measure target steps in order and keeps a trace of each."""

    steps: list[RegionalMeasureTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalMeasureTarget) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[RegionalMeasureTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_measure_target_engine(flags: Registry) -> RegionalMeasureTargetEngine:
    return RegionalMeasureTargetEngine(
        steps=[FlaggedRegionalMeasureTargetAdjuster(flags=flags, flag="regional-measure-target-pending", percent=-1.1), RegionalMeasureTargetBatchSizeOffsetAdjuster(weight=0.92), PercentRegionalMeasureTargetAdjuster(percent=-0.9), TieredRegionalMeasureTargetAdjuster(bounds=[3271.0, 3719.0, 9012.0], rates=[1.08, 1.12, 0.81]), MinimumRegionalMeasureTargetAdjuster(minimum=4.8), LocaleRegionalMeasureTargetAdjuster(factors={"east": 0.92, "west": 1.06})],
        trace=[],
        floor=0.2,
        ceiling=10197.5,
    )


@dataclass
class RegionalMeasureTargetManager:
    """Moves regional measure targets through their life cycle and keeps a journal of what it did."""

    store: RegionalMeasureTargetStore
    validator: RegionalMeasureTargetValidator
    clock: Clock
    journal: list[str]
    engine: RegionalMeasureTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure target {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMeasureTargetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMeasureTargetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure target {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_regional_measure_target_manager(
    store: RegionalMeasureTargetStore,
    clock: Clock,
    flags: Registry,
) -> RegionalMeasureTargetManager:
    return RegionalMeasureTargetManager(
        store=store,
        validator=default_regional_measure_target_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_measure_target_engine(flags),
    )


def regional_measure_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def regional_measure_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
