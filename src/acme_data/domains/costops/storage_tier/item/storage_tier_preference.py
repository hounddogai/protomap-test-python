"""Storage tier preferences: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class StorageTierPreferenceStatus(StrEnum):
    """Where a storage tier preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StorageTierPreference:
    """One storage tier preference, with what the planners need to act on it."""

    code: str
    name: str
    weight: float
    floor_value: float
    job_id: str
    starts_at: int
    attributes: dict[str, str]
    status: StorageTierPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierPreferenceStatus) -> bool:
        match self.status:
            case StorageTierPreferenceStatus.REQUESTED:
                match next_:
                    case StorageTierPreferenceStatus.GRANTED | StorageTierPreferenceStatus.EXPIRED:
                        return True
                return False
            case StorageTierPreferenceStatus.GRANTED:
                return next_ == StorageTierPreferenceStatus.REVOKED or next_ == StorageTierPreferenceStatus.EXPIRED
            case StorageTierPreferenceStatus.REVOKED:
                match next_:
                    case StorageTierPreferenceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.weight * self.floor_value, 2)

    def copy(self) -> StorageTierPreference:
        return StorageTierPreference(
            code=self.code,
            name=self.name,
            weight=self.weight,
            floor_value=self.floor_value,
            job_id=self.job_id,
            starts_at=self.starts_at,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_preference(code: str, name: str) -> StorageTierPreference:
    """Starts a storage tier preference in status requested."""
    return StorageTierPreference(
        code=code,
        name=name,
        weight=0.0,
        floor_value=0.0,
        job_id="",
        starts_at=0,
        attributes={},
        status=StorageTierPreferenceStatus.REQUESTED,
    )


class StorageTierPreferenceRule(Protocol):
    """A rule a storage tier preference must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierPreference) -> list[str]: ...


@dataclass
class StorageTierPreferenceNameLengthRule:
    max_length: int

    def check(self, item: StorageTierPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StorageTierPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class StorageTierPreferenceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierPreference) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierPreferenceJobIdLengthRule:
    max_length: int

    def check(self, item: StorageTierPreference) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierPreferenceValidator:
    """Runs every rule of a storage tier preference."""

    rules: list[StorageTierPreferenceRule]

    def validate(self, item: StorageTierPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_preference_validator() -> StorageTierPreferenceValidator:
    return StorageTierPreferenceValidator(
        rules=[StorageTierPreferenceNameLengthRule(max_length=3600), StorageTierPreferenceAllowedCodeRule(allowed=["strict", "rolling", "scheduled"]), StorageTierPreferenceFloorValueRangeRule(min=3.4, max=3670.4), StorageTierPreferenceJobIdLengthRule(max_length=16)],
    )


class StorageTierPreferenceStore(Protocol):
    """Keeps storage tier preferences by code."""

    def find(self, code: str) -> StorageTierPreference | None: ...

    def save(self, item: StorageTierPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierPreference]: ...


@dataclass
class MemoryStorageTierPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierPreference]
    order: list[str]

    def find(self, code: str) -> StorageTierPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierPreference) -> None:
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

    def list(self) -> list[StorageTierPreference]:
        out: list[StorageTierPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_preference_store() -> StorageTierPreferenceStore:
    return MemoryStorageTierPreferenceStore(items={}, order=[])


@dataclass
class CachedStorageTierPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierPreferenceStore
    entries: dict[str, StorageTierPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierPreference]:
        return self.inner.list()


def new_cached_storage_tier_preference_store(
    inner: MemoryStorageTierPreferenceStore,
    ttl: int,
    clock: Clock,
) -> StorageTierPreferenceStore:
    return CachedStorageTierPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierPreferenceQuery:
    """Selects storage tier preferences. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierPreference]) -> list[StorageTierPreference]:
        matched: list[StorageTierPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_preferences(
    store: StorageTierPreferenceStore,
    query: StorageTierPreferenceQuery,
) -> list[StorageTierPreference]:
    return query.apply(store.list())


class StorageTierPreferenceStep(Protocol):
    """One step of the storage tier preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierPreference, value: float) -> float: ...


@dataclass
class RoundingStorageTierPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStorageTierPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStorageTierPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierPreferenceFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: StorageTierPreference, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class NameStorageTierPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StorageTierPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStorageTierPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierPreferenceEngine:
    """Runs the storage tier preference steps in order and keeps a trace of each."""

    steps: list[StorageTierPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierPreference) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_preference_engine() -> StorageTierPreferenceEngine:
    return StorageTierPreferenceEngine(
        steps=[RoundingStorageTierPreferenceAdjuster(step=0.5), PercentStorageTierPreferenceAdjuster(percent=-1.1), CapStorageTierPreferenceAdjuster(cap=28506.0), StorageTierPreferenceFloorValueOffsetAdjuster(weight=0.48), NameStorageTierPreferenceAdjuster(factors={"north": 1.15, "online": 0.76, "retail": 0.79}), TieredStorageTierPreferenceAdjuster(bounds=[542.0, 2621.0, 5315.0, 8612.0], rates=[0.86, 1.04, 1.17, 0.96])],
        trace=[],
        floor=1.7,
        ceiling=41497.9,
    )


def normalize_storage_tier_preference_code(code: str) -> str:
    """Puts a storage tier preference code in its canonical STP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STP-"):
        return clean
    return f"STP-{clean.replace(' ', '-')}"


def merge_storage_tier_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def storage_tier_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def storage_tier_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
