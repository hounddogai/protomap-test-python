"""Capped storage tier preferences: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class CappedStorageTierPreferenceStatus(StrEnum):
    """Where a capped storage tier preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedStorageTierPreference:
    """The record of a capped storage tier preference and its current status."""

    code: str
    title: str
    batch_size: int
    budget: float
    attributes: dict[str, str]
    summary: str
    schema_version: int
    status: CappedStorageTierPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStorageTierPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedStorageTierPreferenceStatus) -> bool:
        match self.status:
            case CappedStorageTierPreferenceStatus.DRAFT:
                return next_ == CappedStorageTierPreferenceStatus.ACTIVE or next_ == CappedStorageTierPreferenceStatus.CLOSED
            case CappedStorageTierPreferenceStatus.PENDING:
                return next_ == CappedStorageTierPreferenceStatus.SUSPENDED or next_ == CappedStorageTierPreferenceStatus.CLOSED
            case CappedStorageTierPreferenceStatus.ACTIVE:
                match next_:
                    case CappedStorageTierPreferenceStatus.SUSPENDED | CappedStorageTierPreferenceStatus.CLOSED:
                        return True
                return False
            case CappedStorageTierPreferenceStatus.SUSPENDED:
                return next_ == CappedStorageTierPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: CappedStorageTierPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped storage tier preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.budget * float(self.batch_size), 2)

    def copy(self) -> CappedStorageTierPreference:
        return CappedStorageTierPreference(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            budget=self.budget,
            attributes=self.attributes,
            summary=self.summary,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_storage_tier_preference(code: str, title: str) -> CappedStorageTierPreference:
    """Starts a capped storage tier preference in status draft."""
    return CappedStorageTierPreference(
        code=code,
        title=title,
        batch_size=0,
        budget=0.0,
        attributes={},
        summary="",
        schema_version=0,
        status=CappedStorageTierPreferenceStatus.DRAFT,
    )


class CappedStorageTierPreferenceRule(Protocol):
    """A rule a capped storage tier preference must pass. Check returns its problems, or none."""

    def check(self, item: CappedStorageTierPreference) -> list[str]: ...


@dataclass
class CappedStorageTierPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: CappedStorageTierPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedStorageTierPreferenceRequiredCodeRule:
    message: str

    def check(self, item: CappedStorageTierPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStorageTierPreferenceAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: CappedStorageTierPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is missing"]
        return []


@dataclass
class CappedStorageTierPreferenceRequiredSummaryRule:
    message: str

    def check(self, item: CappedStorageTierPreference) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStorageTierPreferenceValidator:
    """Runs every rule of a capped storage tier preference."""

    rules: list[CappedStorageTierPreferenceRule]

    def validate(self, item: CappedStorageTierPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedStorageTierPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStorageTierPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_storage_tier_preference_validator() -> CappedStorageTierPreferenceValidator:
    return CappedStorageTierPreferenceValidator(
        rules=[CappedStorageTierPreferenceCodePrefixRule(prefix="ACM"), CappedStorageTierPreferenceRequiredCodeRule(message="capped storage tier preference needs a value"), CappedStorageTierPreferenceAllowedSummaryRule(allowed=["regional", "strict"]), CappedStorageTierPreferenceRequiredSummaryRule(message="capped storage tier preference needs a value")],
    )


class CappedStorageTierPreferenceStore(Protocol):
    """Keeps capped storage tier preferences by code."""

    def find(self, code: str) -> CappedStorageTierPreference | None: ...

    def save(self, item: CappedStorageTierPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStorageTierPreference]: ...


@dataclass
class MemoryCappedStorageTierPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStorageTierPreference]
    order: list[str]

    def find(self, code: str) -> CappedStorageTierPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStorageTierPreference) -> None:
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

    def list(self) -> list[CappedStorageTierPreference]:
        out: list[CappedStorageTierPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_storage_tier_preference_store() -> CappedStorageTierPreferenceStore:
    return MemoryCappedStorageTierPreferenceStore(items={}, order=[])


@dataclass
class CachedCappedStorageTierPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStorageTierPreferenceStore
    entries: dict[str, CappedStorageTierPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStorageTierPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStorageTierPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStorageTierPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStorageTierPreference]:
        return self.inner.list()


def new_cached_capped_storage_tier_preference_store(
    inner: MemoryCappedStorageTierPreferenceStore,
    ttl: int,
    clock: Clock,
) -> CappedStorageTierPreferenceStore:
    return CachedCappedStorageTierPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStorageTierPreferenceQuery:
    """Selects capped storage tier preferences. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStorageTierPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStorageTierPreference]) -> list[CappedStorageTierPreference]:
        matched: list[CappedStorageTierPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_storage_tier_preferences(
    store: CappedStorageTierPreferenceStore,
    query: CappedStorageTierPreferenceQuery,
) -> list[CappedStorageTierPreference]:
    return query.apply(store.list())


class CappedStorageTierPreferenceFactor(Protocol):
    """One step of the capped storage tier preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedStorageTierPreference, value: float) -> float: ...


@dataclass
class MinimumCappedStorageTierPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedStorageTierPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedStorageTierPreferenceBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: CappedStorageTierPreference, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class TitleCappedStorageTierPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedStorageTierPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedStorageTierPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedStorageTierPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedStorageTierPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedStorageTierPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedStorageTierPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedStorageTierPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedStorageTierPreferenceEngine:
    """Runs the capped storage tier preference steps in order and keeps a trace of each."""

    steps: list[CappedStorageTierPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedStorageTierPreference) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedStorageTierPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_storage_tier_preference_engine(flags: Registry) -> CappedStorageTierPreferenceEngine:
    return CappedStorageTierPreferenceEngine(
        steps=[MinimumCappedStorageTierPreferenceAdjuster(minimum=36.1), CappedStorageTierPreferenceBudgetOffsetAdjuster(weight=0.63), TitleCappedStorageTierPreferenceAdjuster(factors={"north": 0.85}), CapCappedStorageTierPreferenceAdjuster(cap=34514.0), PercentCappedStorageTierPreferenceAdjuster(percent=-5.9), FlaggedCappedStorageTierPreferenceAdjuster(flags=flags, flag="capped-storage-tier-preference-adaptive", percent=-3.4)],
        trace=[],
        floor=3.1,
        ceiling=5215.5,
    )


def classify_capped_storage_tier_preference(score: float) -> str:
    """Names the band a capped storage tier preference score falls in."""
    if score < 57.2:
        return "medium"
    if score < 69.2:
        return "high"
    return "elevated"


def capped_storage_tier_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
