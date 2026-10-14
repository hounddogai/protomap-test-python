"""Rolling measure mappings: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class RollingMeasureMappingStatus(StrEnum):
    """Where a rolling measure mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingMeasureMapping:
    """A rolling measure mapping as the measure team keeps it."""

    code: str
    title: str
    ratio: float
    retries: int
    version: int
    cost: float
    status: RollingMeasureMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasureMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasureMappingStatus) -> bool:
        match self.status:
            case RollingMeasureMappingStatus.REQUESTED:
                match next_:
                    case RollingMeasureMappingStatus.REVOKED | RollingMeasureMappingStatus.EXPIRED:
                        return True
                return False
            case RollingMeasureMappingStatus.GRANTED:
                match next_:
                    case RollingMeasureMappingStatus.REVOKED | RollingMeasureMappingStatus.EXPIRED:
                        return True
                return False
            case RollingMeasureMappingStatus.REVOKED:
                return next_ == RollingMeasureMappingStatus.EXPIRED
        return False

    def move_to(self, next_: RollingMeasureMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'rolling measure mapping'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.version) + float(self.retries), 2)

    def copy(self) -> RollingMeasureMapping:
        return RollingMeasureMapping(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            retries=self.retries,
            version=self.version,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_measure_mapping(code: str, title: str) -> RollingMeasureMapping:
    """Starts a rolling measure mapping in status requested."""
    return RollingMeasureMapping(
        code=code,
        title=title,
        ratio=0.0,
        retries=0,
        version=0,
        cost=0.0,
        status=RollingMeasureMappingStatus.REQUESTED,
    )


class RollingMeasureMappingRule(Protocol):
    """A rule a rolling measure mapping must pass. Check returns its problems, or none."""

    def check(self, item: RollingMeasureMapping) -> list[str]: ...


@dataclass
class RollingMeasureMappingCostRangeRule:
    min: float
    max: float

    def check(self, item: RollingMeasureMapping) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RollingMeasureMappingRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingMeasureMapping) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RollingMeasureMappingCodePrefixRule:
    prefix: str

    def check(self, item: RollingMeasureMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingMeasureMappingVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingMeasureMapping) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMeasureMappingTitleLengthRule:
    max_length: int

    def check(self, item: RollingMeasureMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureMappingCodeLengthRule:
    max_length: int

    def check(self, item: RollingMeasureMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureMappingValidator:
    """Runs every rule of a rolling measure mapping."""

    rules: list[RollingMeasureMappingRule]

    def validate(self, item: RollingMeasureMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMeasureMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMeasureMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_measure_mapping_validator() -> RollingMeasureMappingValidator:
    return RollingMeasureMappingValidator(
        rules=[RollingMeasureMappingCostRangeRule(min=8.8, max=4565.8), RollingMeasureMappingRatioRangeRule(min=3.6, max=738.6), RollingMeasureMappingCodePrefixRule(prefix="Q"), RollingMeasureMappingVersionRangeRule(min=80, max=1000), RollingMeasureMappingTitleLengthRule(max_length=3600), RollingMeasureMappingCodeLengthRule(max_length=120)],
    )


class RollingMeasureMappingStore(Protocol):
    """Keeps rolling measure mappings by code."""

    def find(self, code: str) -> RollingMeasureMapping | None: ...

    def save(self, item: RollingMeasureMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMeasureMapping]: ...


@dataclass
class MemoryRollingMeasureMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMeasureMapping]
    order: list[str]

    def find(self, code: str) -> RollingMeasureMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMeasureMapping) -> None:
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

    def list(self) -> list[RollingMeasureMapping]:
        out: list[RollingMeasureMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_measure_mapping_store() -> RollingMeasureMappingStore:
    return MemoryRollingMeasureMappingStore(items={}, order=[])


@dataclass
class CachedRollingMeasureMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMeasureMappingStore
    entries: dict[str, RollingMeasureMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMeasureMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMeasureMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMeasureMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMeasureMapping]:
        return self.inner.list()


def new_cached_rolling_measure_mapping_store(
    inner: MemoryRollingMeasureMappingStore,
    ttl: int,
    clock: Clock,
) -> RollingMeasureMappingStore:
    return CachedRollingMeasureMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMeasureMappingQuery:
    """Selects rolling measure mappings. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMeasureMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMeasureMapping]) -> list[RollingMeasureMapping]:
        matched: list[RollingMeasureMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_measure_mappings(
    store: RollingMeasureMappingStore,
    query: RollingMeasureMappingQuery,
) -> list[RollingMeasureMapping]:
    return query.apply(store.list())


class RollingMeasureMappingStep(Protocol):
    """One step of the rolling measure mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMeasureMapping, value: float) -> float: ...


@dataclass
class FlaggedRollingMeasureMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingMeasureMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingMeasureMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingMeasureMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingMeasureMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingMeasureMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingMeasureMappingEngine:
    """Runs the rolling measure mapping steps in order and keeps a trace of each."""

    steps: list[RollingMeasureMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingMeasureMapping) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[RollingMeasureMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_measure_mapping_engine(flags: Registry) -> RollingMeasureMappingEngine:
    return RollingMeasureMappingEngine(
        steps=[FlaggedRollingMeasureMappingAdjuster(flags=flags, flag="rolling-measure-mapping-capped", percent=5.9), TieredRollingMeasureMappingAdjuster(bounds=[2381.0, 7509.0], rates=[1.05, 1.04]), MinimumRollingMeasureMappingAdjuster(minimum=15.7)],
        trace=[],
        floor=0.5,
        ceiling=68570.7,
    )


@dataclass
class RollingMeasureMappingCoordinator:
    """Moves rolling measure mappings through their life cycle and keeps a journal of what it did."""

    store: RollingMeasureMappingStore
    validator: RollingMeasureMappingValidator
    clock: Clock
    journal: list[str]
    engine: RollingMeasureMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMeasureMappingStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMeasureMappingStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure mapping {code} not found")
        result = self.engine.price(item)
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


def new_rolling_measure_mapping_coordinator(
    store: RollingMeasureMappingStore,
    clock: Clock,
    flags: Registry,
) -> RollingMeasureMappingCoordinator:
    return RollingMeasureMappingCoordinator(
        store=store,
        validator=default_rolling_measure_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_measure_mapping_engine(flags),
    )


def classify_rolling_measure_mapping(score: float) -> str:
    """Names the band a rolling measure mapping score falls in."""
    if score < 31.9:
        return "elevated"
    if score < 69.8:
        return "minimal"
    if score < 77.1:
        return "low"
    if score < 77.9:
        return "critical"
    return "high"


def rolling_measure_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
