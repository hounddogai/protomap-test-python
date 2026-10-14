"""Capped guardrail mappings: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class CappedGuardrailMappingStatus(StrEnum):
    """Where a capped guardrail mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedGuardrailMapping:
    """One capped guardrail mapping, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    column: str
    maximum: float
    freshness_hours: int
    status: CappedGuardrailMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedGuardrailMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedGuardrailMappingStatus) -> bool:
        match self.status:
            case CappedGuardrailMappingStatus.CREATED:
                match next_:
                    case CappedGuardrailMappingStatus.RETIRED:
                        return True
                return False
            case CappedGuardrailMappingStatus.VALIDATED:
                match next_:
                    case CappedGuardrailMappingStatus.PUBLISHED | CappedGuardrailMappingStatus.RETIRED:
                        return True
                return False
            case CappedGuardrailMappingStatus.PUBLISHED:
                return next_ == CappedGuardrailMappingStatus.RETIRED
        return False

    def move_to(self, next_: CappedGuardrailMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped guardrail mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped guardrail mapping'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.sample_rate + self.maximum, 2)

    def copy(self) -> CappedGuardrailMapping:
        return CappedGuardrailMapping(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            column=self.column,
            maximum=self.maximum,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_guardrail_mapping(code: str, title: str) -> CappedGuardrailMapping:
    """Starts a capped guardrail mapping in status created."""
    return CappedGuardrailMapping(
        code=code,
        title=title,
        sample_rate=0.0,
        column="",
        maximum=0.0,
        freshness_hours=0,
        status=CappedGuardrailMappingStatus.CREATED,
    )


class CappedGuardrailMappingRule(Protocol):
    """A rule a capped guardrail mapping must pass. Check returns its problems, or none."""

    def check(self, item: CappedGuardrailMapping) -> list[str]: ...


@dataclass
class CappedGuardrailMappingMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedGuardrailMapping) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedGuardrailMappingCodePrefixRule:
    prefix: str

    def check(self, item: CappedGuardrailMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedGuardrailMappingRequiredTitleRule:
    message: str

    def check(self, item: CappedGuardrailMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGuardrailMappingValidator:
    """Runs every rule of a capped guardrail mapping."""

    rules: list[CappedGuardrailMappingRule]

    def validate(self, item: CappedGuardrailMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedGuardrailMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedGuardrailMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_guardrail_mapping_validator() -> CappedGuardrailMappingValidator:
    return CappedGuardrailMappingValidator(
        rules=[CappedGuardrailMappingMaximumRangeRule(min=9.4, max=600.0), CappedGuardrailMappingCodePrefixRule(prefix="OPS"), CappedGuardrailMappingRequiredTitleRule(message="capped guardrail mapping needs this field")],
    )


class CappedGuardrailMappingStore(Protocol):
    """Keeps capped guardrail mappings by code."""

    def find(self, code: str) -> CappedGuardrailMapping | None: ...

    def save(self, item: CappedGuardrailMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedGuardrailMapping]: ...


@dataclass
class MemoryCappedGuardrailMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedGuardrailMapping]
    order: list[str]

    def find(self, code: str) -> CappedGuardrailMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedGuardrailMapping) -> None:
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

    def list(self) -> list[CappedGuardrailMapping]:
        out: list[CappedGuardrailMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_guardrail_mapping_store() -> CappedGuardrailMappingStore:
    return MemoryCappedGuardrailMappingStore(items={}, order=[])


@dataclass
class CachedCappedGuardrailMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedGuardrailMappingStore
    entries: dict[str, CappedGuardrailMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedGuardrailMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedGuardrailMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedGuardrailMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedGuardrailMapping]:
        return self.inner.list()


def new_cached_capped_guardrail_mapping_store(
    inner: MemoryCappedGuardrailMappingStore,
    ttl: int,
    clock: Clock,
) -> CappedGuardrailMappingStore:
    return CachedCappedGuardrailMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedGuardrailMappingQuery:
    """Selects capped guardrail mappings. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedGuardrailMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedGuardrailMapping]) -> list[CappedGuardrailMapping]:
        matched: list[CappedGuardrailMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_guardrail_mappings(
    store: CappedGuardrailMappingStore,
    query: CappedGuardrailMappingQuery,
) -> list[CappedGuardrailMapping]:
    return query.apply(store.list())


class CappedGuardrailMappingStep(Protocol):
    """One step of the capped guardrail mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedGuardrailMapping, value: float) -> float: ...


@dataclass
class CappedGuardrailMappingSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: CappedGuardrailMapping, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredCappedGuardrailMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedGuardrailMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCappedGuardrailMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedGuardrailMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedGuardrailMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedGuardrailMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedGuardrailMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedGuardrailMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCappedGuardrailMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedGuardrailMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedGuardrailMappingEngine:
    """Runs the capped guardrail mapping steps in order and keeps a trace of each."""

    steps: list[CappedGuardrailMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedGuardrailMapping) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedGuardrailMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_guardrail_mapping_engine(flags: Registry) -> CappedGuardrailMappingEngine:
    return CappedGuardrailMappingEngine(
        steps=[CappedGuardrailMappingSampleRateOffsetAdjuster(weight=0.76), TieredCappedGuardrailMappingAdjuster(bounds=[2104.0, 5024.0], rates=[0.87, 0.83]), CapCappedGuardrailMappingAdjuster(cap=30283.0), PercentCappedGuardrailMappingAdjuster(percent=-1.5), MinimumCappedGuardrailMappingAdjuster(minimum=40.3), FlaggedCappedGuardrailMappingAdjuster(flags=flags, flag="capped-guardrail-mapping-lenient", percent=-4.1)],
        trace=[],
        floor=1.6,
        ceiling=4799.1,
    )


@dataclass
class CappedGuardrailMappingService:
    """Moves capped guardrail mappings through their life cycle and keeps a journal of what it did."""

    store: CappedGuardrailMappingStore
    validator: CappedGuardrailMappingValidator
    clock: Clock
    journal: list[str]
    engine: CappedGuardrailMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped guardrail mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedGuardrailMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped guardrail mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedGuardrailMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped guardrail mapping {code} not found")
        result = self.engine.evaluate(item)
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


def new_capped_guardrail_mapping_service(
    store: CappedGuardrailMappingStore,
    clock: Clock,
    flags: Registry,
) -> CappedGuardrailMappingService:
    return CappedGuardrailMappingService(
        store=store,
        validator=default_capped_guardrail_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_guardrail_mapping_engine(flags),
    )


def classify_capped_guardrail_mapping(score: float) -> str:
    """Names the band a capped guardrail mapping score falls in."""
    if score < 17.6:
        return "medium"
    if score < 74.8:
        return "elevated"
    return "high"


def capped_guardrail_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
