"""Legacy exposure records: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyExposureRecordStatus(StrEnum):
    """Where a legacy exposure record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyExposureRecord:
    """One legacy exposure record, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    score: float
    column: str
    tags: list[str]
    cost: float
    freshness_hours: int
    retries: int
    category: str
    minimum: float
    status: LegacyExposureRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExposureRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyExposureRecordStatus) -> bool:
        match self.status:
            case LegacyExposureRecordStatus.CREATED:
                match next_:
                    case LegacyExposureRecordStatus.PUBLISHED | LegacyExposureRecordStatus.RETIRED:
                        return True
                return False
            case LegacyExposureRecordStatus.VALIDATED:
                match next_:
                    case LegacyExposureRecordStatus.PUBLISHED | LegacyExposureRecordStatus.RETIRED:
                        return True
                return False
            case LegacyExposureRecordStatus.PUBLISHED:
                match next_:
                    case LegacyExposureRecordStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExposureRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy exposure record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) + self.score, 2)

    def copy(self) -> LegacyExposureRecord:
        return LegacyExposureRecord(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            score=self.score,
            column=self.column,
            tags=self.tags,
            cost=self.cost,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            category=self.category,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_exposure_record(code: str, label: str) -> LegacyExposureRecord:
    """Starts a legacy exposure record in status created."""
    return LegacyExposureRecord(
        code=code,
        label=label,
        capacity=0,
        score=0.0,
        column="",
        tags=[],
        cost=0.0,
        freshness_hours=0,
        retries=0,
        category="",
        minimum=0.0,
        status=LegacyExposureRecordStatus.CREATED,
    )


class LegacyExposureRecordRule(Protocol):
    """A rule a legacy exposure record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExposureRecord) -> list[str]: ...


@dataclass
class LegacyExposureRecordCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExposureRecord) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LegacyExposureRecordRequiredColumnRule:
    message: str

    def check(self, item: LegacyExposureRecord) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExposureRecordCodePrefixRule:
    prefix: str

    def check(self, item: LegacyExposureRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyExposureRecordValidator:
    """Runs every rule of a legacy exposure record."""

    rules: list[LegacyExposureRecordRule]

    def validate(self, item: LegacyExposureRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExposureRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExposureRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_exposure_record_validator() -> LegacyExposureRecordValidator:
    return LegacyExposureRecordValidator(
        rules=[LegacyExposureRecordCapacityRangeRule(min=16, max=120), LegacyExposureRecordRequiredColumnRule(message="legacy exposure record needs an entry"), LegacyExposureRecordCodePrefixRule(prefix="ACM")],
    )


class LegacyExposureRecordStore(Protocol):
    """Keeps legacy exposure records by code."""

    def find(self, code: str) -> LegacyExposureRecord | None: ...

    def save(self, item: LegacyExposureRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExposureRecord]: ...


@dataclass
class MemoryLegacyExposureRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExposureRecord]
    order: list[str]

    def find(self, code: str) -> LegacyExposureRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExposureRecord) -> None:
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

    def list(self) -> list[LegacyExposureRecord]:
        out: list[LegacyExposureRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_exposure_record_store() -> LegacyExposureRecordStore:
    return MemoryLegacyExposureRecordStore(items={}, order=[])


@dataclass
class CachedLegacyExposureRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExposureRecordStore
    entries: dict[str, LegacyExposureRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExposureRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExposureRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExposureRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExposureRecord]:
        return self.inner.list()


def new_cached_legacy_exposure_record_store(
    inner: MemoryLegacyExposureRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyExposureRecordStore:
    return CachedLegacyExposureRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExposureRecordQuery:
    """Selects legacy exposure records. Empty fields match all."""

    category: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExposureRecord) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExposureRecord]) -> list[LegacyExposureRecord]:
        matched: list[LegacyExposureRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_exposure_records(
    store: LegacyExposureRecordStore,
    query: LegacyExposureRecordQuery,
) -> list[LegacyExposureRecord]:
    return query.apply(store.list())


class LegacyExposureRecordFactor(Protocol):
    """One step of the legacy exposure record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExposureRecord, value: float) -> float: ...


@dataclass
class CapLegacyExposureRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyExposureRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyExposureRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyExposureRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLegacyExposureRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyExposureRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryLegacyExposureRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyExposureRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyExposureRecordCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: LegacyExposureRecord, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class LegacyExposureRecordEngine:
    """Runs the legacy exposure record steps in order and keeps a trace of each."""

    steps: list[LegacyExposureRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyExposureRecord) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyExposureRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_exposure_record_engine() -> LegacyExposureRecordEngine:
    return LegacyExposureRecordEngine(
        steps=[CapLegacyExposureRecordAdjuster(cap=12647.0), MinimumLegacyExposureRecordAdjuster(minimum=33.6), TieredLegacyExposureRecordAdjuster(bounds=[667.0, 1622.0, 5165.0, 9640.0], rates=[0.88, 1.19, 0.87, 1.11]), CategoryLegacyExposureRecordAdjuster(factors={"north": 1.24, "central": 1.03}), LegacyExposureRecordCostOffsetAdjuster(weight=0.69)],
        trace=[],
        floor=3.5,
        ceiling=62185.2,
    )


def legacy_exposure_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65109.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65109.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_exposure_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_exposure_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-exposure-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_exposure_record_code(code: str) -> str:
    """Puts a legacy exposure record code in its canonical LER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LER-"):
        return clean
    return f"LER-{clean.replace(' ', '-')}"
