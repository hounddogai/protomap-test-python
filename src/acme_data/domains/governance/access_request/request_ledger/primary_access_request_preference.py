"""Primary access request preferences: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.metric.audit_metric import audit_metric_weight
from acme_data.domains.governance.audit.metric.fallback_audit_cycle import FallbackAuditCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryAccessRequestPreferenceStatus(StrEnum):
    """Where a primary access request preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryAccessRequestPreference:
    """A primary access request preference as the access request team keeps it."""

    code: str
    name: str
    row_count: int
    bytes_scanned: int
    phone: str
    dataset_id: str
    active: bool
    status: PrimaryAccessRequestPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAccessRequestPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAccessRequestPreferenceStatus) -> bool:
        match self.status:
            case PrimaryAccessRequestPreferenceStatus.PLANNED:
                match next_:
                    case PrimaryAccessRequestPreferenceStatus.SCHEDULED:
                        return True
                return False
            case PrimaryAccessRequestPreferenceStatus.SCHEDULED:
                return next_ == PrimaryAccessRequestPreferenceStatus.IN_PROGRESS or next_ == PrimaryAccessRequestPreferenceStatus.COMPLETED
            case PrimaryAccessRequestPreferenceStatus.IN_PROGRESS:
                return next_ == PrimaryAccessRequestPreferenceStatus.COMPLETED
            case PrimaryAccessRequestPreferenceStatus.COMPLETED:
                return next_ == PrimaryAccessRequestPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryAccessRequestPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary access request preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.row_count), 2)

    def copy(self) -> PrimaryAccessRequestPreference:
        return PrimaryAccessRequestPreference(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            phone=self.phone,
            dataset_id=self.dataset_id,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_access_request_preference(code: str, name: str) -> PrimaryAccessRequestPreference:
    """Starts a primary access request preference in status planned."""
    return PrimaryAccessRequestPreference(
        code=code,
        name=name,
        row_count=0,
        bytes_scanned=0,
        phone="",
        dataset_id="",
        active=False,
        status=PrimaryAccessRequestPreferenceStatus.PLANNED,
    )


class PrimaryAccessRequestPreferenceRule(Protocol):
    """A rule a primary access request preference must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAccessRequestPreference) -> list[str]: ...


@dataclass
class PrimaryAccessRequestPreferenceActiveGuardRule:
    limit: int

    def check(self, item: PrimaryAccessRequestPreference) -> list[str]:
        if item.active and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while active"]
        return []


@dataclass
class PrimaryAccessRequestPreferenceRequiredCodeRule:
    message: str

    def check(self, item: PrimaryAccessRequestPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAccessRequestPreferenceRequiredDatasetIdRule:
    message: str

    def check(self, item: PrimaryAccessRequestPreference) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAccessRequestPreferenceRequiredNameRule:
    message: str

    def check(self, item: PrimaryAccessRequestPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAccessRequestPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryAccessRequestPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAccessRequestPreferenceValidator:
    """Runs every rule of a primary access request preference."""

    rules: list[PrimaryAccessRequestPreferenceRule]

    def validate(self, item: PrimaryAccessRequestPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAccessRequestPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAccessRequestPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_access_request_preference_validator() -> PrimaryAccessRequestPreferenceValidator:
    return PrimaryAccessRequestPreferenceValidator(
        rules=[PrimaryAccessRequestPreferenceActiveGuardRule(limit=255), PrimaryAccessRequestPreferenceRequiredCodeRule(message="primary access request preference needs a value"), PrimaryAccessRequestPreferenceRequiredDatasetIdRule(message="primary access request preference needs an entry"), PrimaryAccessRequestPreferenceRequiredNameRule(message="primary access request preference needs a value"), PrimaryAccessRequestPreferenceCodeLengthRule(max_length=3600)],
    )


class PrimaryAccessRequestPreferenceStore(Protocol):
    """Keeps primary access request preferences by code."""

    def find(self, code: str) -> PrimaryAccessRequestPreference | None: ...

    def save(self, item: PrimaryAccessRequestPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAccessRequestPreference]: ...


@dataclass
class MemoryPrimaryAccessRequestPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAccessRequestPreference]
    order: list[str]

    def find(self, code: str) -> PrimaryAccessRequestPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAccessRequestPreference) -> None:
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

    def list(self) -> list[PrimaryAccessRequestPreference]:
        out: list[PrimaryAccessRequestPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_access_request_preference_store() -> PrimaryAccessRequestPreferenceStore:
    return MemoryPrimaryAccessRequestPreferenceStore(items={}, order=[])


@dataclass
class CachedPrimaryAccessRequestPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAccessRequestPreferenceStore
    entries: dict[str, PrimaryAccessRequestPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAccessRequestPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAccessRequestPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAccessRequestPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAccessRequestPreference]:
        return self.inner.list()


def new_cached_primary_access_request_preference_store(
    inner: MemoryPrimaryAccessRequestPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAccessRequestPreferenceStore:
    return CachedPrimaryAccessRequestPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryAccessRequestPreferenceQuery:
    """Selects primary access request preferences. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAccessRequestPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAccessRequestPreference]) -> list[PrimaryAccessRequestPreference]:
        matched: list[PrimaryAccessRequestPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_access_request_preferences(
    store: PrimaryAccessRequestPreferenceStore,
    query: PrimaryAccessRequestPreferenceQuery,
) -> list[PrimaryAccessRequestPreference]:
    return query.apply(store.list())


class PrimaryAccessRequestPreferenceModifier(Protocol):
    """One step of the primary access request preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAccessRequestPreference, value: float) -> float: ...


@dataclass
class TieredPrimaryAccessRequestPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryAccessRequestPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryAccessRequestPreferenceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: PrimaryAccessRequestPreference, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumPrimaryAccessRequestPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAccessRequestPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryAccessRequestPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryAccessRequestPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryAccessRequestPreferenceEngine:
    """Runs the primary access request preference steps in order and keeps a trace of each."""

    steps: list[PrimaryAccessRequestPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryAccessRequestPreference) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryAccessRequestPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_access_request_preference_engine() -> PrimaryAccessRequestPreferenceEngine:
    return PrimaryAccessRequestPreferenceEngine(
        steps=[TieredPrimaryAccessRequestPreferenceAdjuster(bounds=[579.0, 5790.0], rates=[0.83, 1.1]), PrimaryAccessRequestPreferenceBytesScannedOffsetAdjuster(weight=0.09), MinimumPrimaryAccessRequestPreferenceAdjuster(minimum=44.9), PercentPrimaryAccessRequestPreferenceAdjuster(percent=-13.8)],
        trace=[],
        floor=2.7,
        ceiling=54951.0,
    )


@dataclass
class PrimaryAccessRequestPreferenceDesk:
    """Moves primary access request preferences through their life cycle and keeps a journal of what it did."""

    store: PrimaryAccessRequestPreferenceStore
    validator: PrimaryAccessRequestPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryAccessRequestPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary access request preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryAccessRequestPreferenceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary access request preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryAccessRequestPreferenceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary access request preference {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_access_request_preference_desk(
    store: PrimaryAccessRequestPreferenceStore,
    clock: Clock,
) -> PrimaryAccessRequestPreferenceDesk:
    return PrimaryAccessRequestPreferenceDesk(
        store=store,
        validator=default_primary_access_request_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_access_request_preference_engine(),
    )


def merge_primary_access_request_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_access_request_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_fallback_audit_cycles_for_preference(items: list[FallbackAuditCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_primary_access_request_preferences_from_cycle(
    items: list[FallbackAuditCycle],
) -> list[PrimaryAccessRequestPreference]:
    out: list[PrimaryAccessRequestPreference] = []
    for item in items:
        derived = new_primary_access_request_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_primary_access_request_preference(item: PrimaryAccessRequestPreference) -> float:
    return audit_metric_weight(2, True)
