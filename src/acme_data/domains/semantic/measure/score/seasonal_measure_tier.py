"""Seasonal measure tiers: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalMeasureTierStatus(StrEnum):
    """Where a seasonal measure tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalMeasureTier:
    """One seasonal measure tier, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    reviewer: str
    description: str
    category: str
    schema_version: int
    locale: str
    status: SeasonalMeasureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMeasureTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMeasureTierStatus) -> bool:
        match self.status:
            case SeasonalMeasureTierStatus.CREATED:
                match next_:
                    case SeasonalMeasureTierStatus.RETIRED:
                        return True
                return False
            case SeasonalMeasureTierStatus.VALIDATED:
                match next_:
                    case SeasonalMeasureTierStatus.PUBLISHED | SeasonalMeasureTierStatus.RETIRED:
                        return True
                return False
            case SeasonalMeasureTierStatus.PUBLISHED:
                return next_ == SeasonalMeasureTierStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalMeasureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal measure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> SeasonalMeasureTier:
        return SeasonalMeasureTier(
            code=self.code,
            title=self.title,
            summary=self.summary,
            reviewer=self.reviewer,
            description=self.description,
            category=self.category,
            schema_version=self.schema_version,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_measure_tier(code: str, title: str) -> SeasonalMeasureTier:
    """Starts a seasonal measure tier in status created."""
    return SeasonalMeasureTier(
        code=code,
        title=title,
        summary="",
        reviewer="",
        description="",
        category="",
        schema_version=0,
        locale="",
        status=SeasonalMeasureTierStatus.CREATED,
    )


class SeasonalMeasureTierRule(Protocol):
    """A rule a seasonal measure tier must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMeasureTier) -> list[str]: ...


@dataclass
class SeasonalMeasureTierCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureTierRequiredSummaryRule:
    message: str

    def check(self, item: SeasonalMeasureTier) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMeasureTierRequiredReviewerRule:
    message: str

    def check(self, item: SeasonalMeasureTier) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMeasureTierValidator:
    """Runs every rule of a seasonal measure tier."""

    rules: list[SeasonalMeasureTierRule]

    def validate(self, item: SeasonalMeasureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMeasureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMeasureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_measure_tier_validator() -> SeasonalMeasureTierValidator:
    return SeasonalMeasureTierValidator(
        rules=[SeasonalMeasureTierCodeLengthRule(max_length=1000), SeasonalMeasureTierRequiredSummaryRule(message="seasonal measure tier needs this field"), SeasonalMeasureTierRequiredReviewerRule(message="seasonal measure tier needs an entry")],
    )


class SeasonalMeasureTierStore(Protocol):
    """Keeps seasonal measure tiers by code."""

    def find(self, code: str) -> SeasonalMeasureTier | None: ...

    def save(self, item: SeasonalMeasureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMeasureTier]: ...


@dataclass
class MemorySeasonalMeasureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMeasureTier]
    order: list[str]

    def find(self, code: str) -> SeasonalMeasureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMeasureTier) -> None:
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

    def list(self) -> list[SeasonalMeasureTier]:
        out: list[SeasonalMeasureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_measure_tier_store() -> SeasonalMeasureTierStore:
    return MemorySeasonalMeasureTierStore(items={}, order=[])


@dataclass
class CachedSeasonalMeasureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMeasureTierStore
    entries: dict[str, SeasonalMeasureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMeasureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMeasureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMeasureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMeasureTier]:
        return self.inner.list()


def new_cached_seasonal_measure_tier_store(
    inner: MemorySeasonalMeasureTierStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMeasureTierStore:
    return CachedSeasonalMeasureTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMeasureTierQuery:
    """Selects seasonal measure tiers. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMeasureTier) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMeasureTier]) -> list[SeasonalMeasureTier]:
        matched: list[SeasonalMeasureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_measure_tiers(
    store: SeasonalMeasureTierStore,
    query: SeasonalMeasureTierQuery,
) -> list[SeasonalMeasureTier]:
    return query.apply(store.list())


class SeasonalMeasureTierAdjuster(Protocol):
    """One step of the seasonal measure tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMeasureTier, value: float) -> float: ...


@dataclass
class CategorySeasonalMeasureTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SeasonalMeasureTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSeasonalMeasureTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalMeasureTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalMeasureTierSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: SeasonalMeasureTier, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumSeasonalMeasureTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMeasureTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalMeasureTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMeasureTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalMeasureTierEngine:
    """Runs the seasonal measure tier steps in order and keeps a trace of each."""

    steps: list[SeasonalMeasureTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalMeasureTier) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalMeasureTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_measure_tier_engine() -> SeasonalMeasureTierEngine:
    return SeasonalMeasureTierEngine(
        steps=[CategorySeasonalMeasureTierAdjuster(factors={"west": 1.23, "online": 1.37}), RoundingSeasonalMeasureTierAdjuster(step=1.0), SeasonalMeasureTierSchemaVersionOffsetAdjuster(weight=0.19), MinimumSeasonalMeasureTierAdjuster(minimum=11.0), TieredSeasonalMeasureTierAdjuster(bounds=[666.0, 7695.0, 7972.0, 9439.0], rates=[0.81, 0.81, 1.03, 1.14])],
        trace=[],
        floor=0.4,
        ceiling=87190.8,
    )


def seasonal_measure_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55583.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55583.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_measure_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_measure_tier_code(code: str) -> str:
    """Puts a seasonal measure tier code in its canonical SMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMT-"):
        return clean
    return f"SMT-{clean.replace(' ', '-')}"


def seasonal_measure_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
