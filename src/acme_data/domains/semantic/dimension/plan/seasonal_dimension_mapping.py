"""Seasonal dimension mappings: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalDimensionMappingStatus(StrEnum):
    """Where a seasonal dimension mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalDimensionMapping:
    """One seasonal dimension mapping, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    maximum: float
    sample_rate: float
    accuracy: float
    column: str
    created_at: int
    dataset_id: str
    null_ratio: float
    weight: float
    status: SeasonalDimensionMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDimensionMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDimensionMappingStatus) -> bool:
        match self.status:
            case SeasonalDimensionMappingStatus.OPEN:
                match next_:
                    case SeasonalDimensionMappingStatus.REOPENED:
                        return True
                return False
            case SeasonalDimensionMappingStatus.IN_REVIEW:
                match next_:
                    case SeasonalDimensionMappingStatus.REOPENED:
                        return True
                return False
            case SeasonalDimensionMappingStatus.RESOLVED:
                return next_ == SeasonalDimensionMappingStatus.REOPENED or next_ == SeasonalDimensionMappingStatus.ARCHIVED
            case SeasonalDimensionMappingStatus.REOPENED:
                match next_:
                    case SeasonalDimensionMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDimensionMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dimension mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_value(self) -> float:
        return round(self.sample_rate * self.accuracy, 2)

    def copy(self) -> SeasonalDimensionMapping:
        return SeasonalDimensionMapping(
            code=self.code,
            title=self.title,
            revision=self.revision,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            accuracy=self.accuracy,
            column=self.column,
            created_at=self.created_at,
            dataset_id=self.dataset_id,
            null_ratio=self.null_ratio,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_dimension_mapping(code: str, title: str) -> SeasonalDimensionMapping:
    """Starts a seasonal dimension mapping in status open."""
    return SeasonalDimensionMapping(
        code=code,
        title=title,
        revision=0,
        maximum=0.0,
        sample_rate=0.0,
        accuracy=0.0,
        column="",
        created_at=0,
        dataset_id="",
        null_ratio=0.0,
        weight=0.0,
        status=SeasonalDimensionMappingStatus.OPEN,
    )


class SeasonalDimensionMappingRule(Protocol):
    """A rule a seasonal dimension mapping must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDimensionMapping) -> list[str]: ...


@dataclass
class SeasonalDimensionMappingCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionMappingDatasetIdLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionMapping) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionMappingSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDimensionMapping) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDimensionMappingAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDimensionMapping) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDimensionMappingRequiredDatasetIdRule:
    message: str

    def check(self, item: SeasonalDimensionMapping) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDimensionMappingValidator:
    """Runs every rule of a seasonal dimension mapping."""

    rules: list[SeasonalDimensionMappingRule]

    def validate(self, item: SeasonalDimensionMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDimensionMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDimensionMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dimension_mapping_validator() -> SeasonalDimensionMappingValidator:
    return SeasonalDimensionMappingValidator(
        rules=[SeasonalDimensionMappingCodeLengthRule(max_length=32), SeasonalDimensionMappingDatasetIdLengthRule(max_length=1000), SeasonalDimensionMappingSampleRateRangeRule(min=4.0, max=752.9), SeasonalDimensionMappingAccuracyRangeRule(min=7.3, max=4459.1), SeasonalDimensionMappingRequiredDatasetIdRule(message="seasonal dimension mapping needs this field")],
    )


class SeasonalDimensionMappingStore(Protocol):
    """Keeps seasonal dimension mappings by code."""

    def find(self, code: str) -> SeasonalDimensionMapping | None: ...

    def save(self, item: SeasonalDimensionMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDimensionMapping]: ...


@dataclass
class MemorySeasonalDimensionMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDimensionMapping]
    order: list[str]

    def find(self, code: str) -> SeasonalDimensionMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDimensionMapping) -> None:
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

    def list(self) -> list[SeasonalDimensionMapping]:
        out: list[SeasonalDimensionMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dimension_mapping_store() -> SeasonalDimensionMappingStore:
    return MemorySeasonalDimensionMappingStore(items={}, order=[])


@dataclass
class CachedSeasonalDimensionMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDimensionMappingStore
    entries: dict[str, SeasonalDimensionMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDimensionMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDimensionMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDimensionMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDimensionMapping]:
        return self.inner.list()


def new_cached_seasonal_dimension_mapping_store(
    inner: MemorySeasonalDimensionMappingStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDimensionMappingStore:
    return CachedSeasonalDimensionMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDimensionMappingQuery:
    """Selects seasonal dimension mappings. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDimensionMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDimensionMapping]) -> list[SeasonalDimensionMapping]:
        matched: list[SeasonalDimensionMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dimension_mappings(
    store: SeasonalDimensionMappingStore,
    query: SeasonalDimensionMappingQuery,
) -> list[SeasonalDimensionMapping]:
    return query.apply(store.list())


class SeasonalDimensionMappingAdjuster(Protocol):
    """One step of the seasonal dimension mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDimensionMapping, value: float) -> float: ...


@dataclass
class CapSeasonalDimensionMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalDimensionMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalDimensionMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalDimensionMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalDimensionMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDimensionMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalDimensionMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalDimensionMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalDimensionMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDimensionMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSeasonalDimensionMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalDimensionMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalDimensionMappingEngine:
    """Runs the seasonal dimension mapping steps in order and keeps a trace of each."""

    steps: list[SeasonalDimensionMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalDimensionMapping) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalDimensionMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_dimension_mapping_engine(flags: Registry) -> SeasonalDimensionMappingEngine:
    return SeasonalDimensionMappingEngine(
        steps=[CapSeasonalDimensionMappingAdjuster(cap=4984.0), PercentSeasonalDimensionMappingAdjuster(percent=7.1), TieredSeasonalDimensionMappingAdjuster(bounds=[5392.0, 7152.0], rates=[0.97, 0.97]), RoundingSeasonalDimensionMappingAdjuster(step=0.05), FlaggedSeasonalDimensionMappingAdjuster(flags=flags, flag="seasonal-dimension-mapping-legacy", percent=-3.3), TitleSeasonalDimensionMappingAdjuster(factors={"north": 0.93, "central": 1.34})],
        trace=[],
        floor=1.6,
        ceiling=56737.5,
    )


@dataclass
class SeasonalDimensionMappingCoordinator:
    """Moves seasonal dimension mappings through their life cycle and keeps a journal of what it did."""

    store: SeasonalDimensionMappingStore
    validator: SeasonalDimensionMappingValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalDimensionMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalDimensionMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalDimensionMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension mapping {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_dimension_mapping_coordinator(
    store: SeasonalDimensionMappingStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalDimensionMappingCoordinator:
    return SeasonalDimensionMappingCoordinator(
        store=store,
        validator=default_seasonal_dimension_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_dimension_mapping_engine(flags),
    )


def probe_seasonal_dimension_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-dimension-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_dimension_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84881.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84881.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_dimension_mapping_code(code: str) -> str:
    """Puts a seasonal dimension mapping code in its canonical SDM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDM-"):
        return clean
    return f"SDM-{clean.replace(' ', '-')}"
