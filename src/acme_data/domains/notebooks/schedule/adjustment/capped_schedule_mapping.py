"""Capped schedule mappings: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedScheduleMappingStatus(StrEnum):
    """Where a capped schedule mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedScheduleMapping:
    """A capped schedule mapping. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    archived: bool
    grace_days: int
    revision: int
    feature_name: str
    starts_at: int
    watermark: int
    status: CappedScheduleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedScheduleMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedScheduleMappingStatus) -> bool:
        match self.status:
            case CappedScheduleMappingStatus.PLANNED:
                match next_:
                    case CappedScheduleMappingStatus.SCHEDULED | CappedScheduleMappingStatus.COMPLETED:
                        return True
                return False
            case CappedScheduleMappingStatus.SCHEDULED:
                return next_ == CappedScheduleMappingStatus.COMPLETED
            case CappedScheduleMappingStatus.IN_PROGRESS:
                match next_:
                    case CappedScheduleMappingStatus.CANCELLED:
                        return True
                return False
            case CappedScheduleMappingStatus.COMPLETED:
                return next_ == CappedScheduleMappingStatus.CANCELLED
        return False

    def move_to(self, next_: CappedScheduleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schedule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'capped schedule mapping'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.revision) * float(self.watermark), 2)

    def copy(self) -> CappedScheduleMapping:
        return CappedScheduleMapping(
            code=self.code,
            label=self.label,
            active=self.active,
            archived=self.archived,
            grace_days=self.grace_days,
            revision=self.revision,
            feature_name=self.feature_name,
            starts_at=self.starts_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_schedule_mapping(code: str, label: str) -> CappedScheduleMapping:
    """Starts a capped schedule mapping in status planned."""
    return CappedScheduleMapping(
        code=code,
        label=label,
        active=False,
        archived=False,
        grace_days=0,
        revision=0,
        feature_name="",
        starts_at=0,
        watermark=0,
        status=CappedScheduleMappingStatus.PLANNED,
    )


class CappedScheduleMappingRule(Protocol):
    """A rule a capped schedule mapping must pass. Check returns its problems, or none."""

    def check(self, item: CappedScheduleMapping) -> list[str]: ...


@dataclass
class CappedScheduleMappingCodeLengthRule:
    max_length: int

    def check(self, item: CappedScheduleMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedScheduleMappingRequiredFeatureNameRule:
    message: str

    def check(self, item: CappedScheduleMapping) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedScheduleMappingAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: CappedScheduleMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is stale"]
        return []


@dataclass
class CappedScheduleMappingGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedScheduleMapping) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedScheduleMappingRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedScheduleMapping) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedScheduleMappingValidator:
    """Runs every rule of a capped schedule mapping."""

    rules: list[CappedScheduleMappingRule]

    def validate(self, item: CappedScheduleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedScheduleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedScheduleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_schedule_mapping_validator() -> CappedScheduleMappingValidator:
    return CappedScheduleMappingValidator(
        rules=[CappedScheduleMappingCodeLengthRule(max_length=16), CappedScheduleMappingRequiredFeatureNameRule(message="capped schedule mapping needs an entry"), CappedScheduleMappingAllowedFeatureNameRule(allowed=["pending"]), CappedScheduleMappingGraceDaysRangeRule(min=3600, max=86400), CappedScheduleMappingRevisionRangeRule(min=64, max=86400)],
    )


class CappedScheduleMappingStore(Protocol):
    """Keeps capped schedule mappings by code."""

    def find(self, code: str) -> CappedScheduleMapping | None: ...

    def save(self, item: CappedScheduleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedScheduleMapping]: ...


@dataclass
class MemoryCappedScheduleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedScheduleMapping]
    order: list[str]

    def find(self, code: str) -> CappedScheduleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedScheduleMapping) -> None:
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

    def list(self) -> list[CappedScheduleMapping]:
        out: list[CappedScheduleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schedule_mapping_store() -> CappedScheduleMappingStore:
    return MemoryCappedScheduleMappingStore(items={}, order=[])


@dataclass
class CachedCappedScheduleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedScheduleMappingStore
    entries: dict[str, CappedScheduleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedScheduleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedScheduleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedScheduleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedScheduleMapping]:
        return self.inner.list()


def new_cached_capped_schedule_mapping_store(
    inner: MemoryCappedScheduleMappingStore,
    ttl: int,
    clock: Clock,
) -> CappedScheduleMappingStore:
    return CachedCappedScheduleMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedScheduleMappingQuery:
    """Selects capped schedule mappings. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedScheduleMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedScheduleMapping]) -> list[CappedScheduleMapping]:
        matched: list[CappedScheduleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schedule_mappings(
    store: CappedScheduleMappingStore,
    query: CappedScheduleMappingQuery,
) -> list[CappedScheduleMapping]:
    return query.apply(store.list())


@dataclass
class CappedScheduleMappingWorkflow:
    """Moves capped schedule mappings through their life cycle and keeps a journal of what it did."""

    store: CappedScheduleMappingStore
    validator: CappedScheduleMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schedule mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedScheduleMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schedule mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedScheduleMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_schedule_mapping_workflow(
    store: CappedScheduleMappingStore,
    clock: Clock,
) -> CappedScheduleMappingWorkflow:
    return CappedScheduleMappingWorkflow(
        store=store,
        validator=default_capped_schedule_mapping_validator(),
        clock=clock,
        journal=[],
    )


def probe_capped_schedule_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-schedule-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_schedule_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_capped_schedule_mapping_code(code: str) -> str:
    """Puts a capped schedule mapping code in its canonical CSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSM-"):
        return clean
    return f"CSM-{clean.replace(' ', '-')}"


def classify_capped_schedule_mapping(score: float) -> str:
    """Names the band a capped schedule mapping score falls in."""
    if score < 52.2:
        return "low"
    if score < 59.9:
        return "ok"
    if score < 72.4:
        return "high"
    return "watch"
