"""Manual steward mappings: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualStewardMappingStatus(StrEnum):
    """Where a manual steward mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualStewardMapping:
    """A manual steward mapping. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    duration_minutes: int
    updated_at: int
    attempts: int
    locale: str
    status: ManualStewardMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualStewardMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualStewardMappingStatus) -> bool:
        match self.status:
            case ManualStewardMappingStatus.DRAFT:
                match next_:
                    case ManualStewardMappingStatus.ACTIVE | ManualStewardMappingStatus.CLOSED:
                        return True
                return False
            case ManualStewardMappingStatus.PENDING:
                return next_ == ManualStewardMappingStatus.SUSPENDED or next_ == ManualStewardMappingStatus.CLOSED
            case ManualStewardMappingStatus.ACTIVE:
                match next_:
                    case ManualStewardMappingStatus.SUSPENDED | ManualStewardMappingStatus.CLOSED:
                        return True
                return False
            case ManualStewardMappingStatus.SUSPENDED:
                return next_ == ManualStewardMappingStatus.CLOSED
        return False

    def move_to(self, next_: ManualStewardMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual steward mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.schema_version) - float(self.updated_at), 2)

    def copy(self) -> ManualStewardMapping:
        return ManualStewardMapping(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            attempts=self.attempts,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_steward_mapping(code: str, name: str) -> ManualStewardMapping:
    """Starts a manual steward mapping in status draft."""
    return ManualStewardMapping(
        code=code,
        name=name,
        schema_version=0,
        duration_minutes=0,
        updated_at=0,
        attempts=0,
        locale="",
        status=ManualStewardMappingStatus.DRAFT,
    )


class ManualStewardMappingRule(Protocol):
    """A rule a manual steward mapping must pass. Check returns its problems, or none."""

    def check(self, item: ManualStewardMapping) -> list[str]: ...


@dataclass
class ManualStewardMappingSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualStewardMapping) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ManualStewardMappingUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualStewardMapping) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualStewardMappingLocaleLengthRule:
    max_length: int

    def check(self, item: ManualStewardMapping) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualStewardMappingRequiredCodeRule:
    message: str

    def check(self, item: ManualStewardMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStewardMappingAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ManualStewardMapping) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualStewardMappingValidator:
    """Runs every rule of a manual steward mapping."""

    rules: list[ManualStewardMappingRule]

    def validate(self, item: ManualStewardMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualStewardMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualStewardMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_steward_mapping_validator() -> ManualStewardMappingValidator:
    return ManualStewardMappingValidator(
        rules=[ManualStewardMappingSchemaVersionRangeRule(min=80, max=1000), ManualStewardMappingUpdatedAtRangeRule(min=16, max=80), ManualStewardMappingLocaleLengthRule(max_length=1000), ManualStewardMappingRequiredCodeRule(message="manual steward mapping needs an entry"), ManualStewardMappingAttemptsRangeRule(min=255, max=1000)],
    )


class ManualStewardMappingStore(Protocol):
    """Keeps manual steward mappings by code."""

    def find(self, code: str) -> ManualStewardMapping | None: ...

    def save(self, item: ManualStewardMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualStewardMapping]: ...


@dataclass
class MemoryManualStewardMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualStewardMapping]
    order: list[str]

    def find(self, code: str) -> ManualStewardMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualStewardMapping) -> None:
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

    def list(self) -> list[ManualStewardMapping]:
        out: list[ManualStewardMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_steward_mapping_store() -> ManualStewardMappingStore:
    return MemoryManualStewardMappingStore(items={}, order=[])


@dataclass
class CachedManualStewardMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualStewardMappingStore
    entries: dict[str, ManualStewardMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualStewardMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualStewardMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualStewardMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualStewardMapping]:
        return self.inner.list()


def new_cached_manual_steward_mapping_store(
    inner: MemoryManualStewardMappingStore,
    ttl: int,
    clock: Clock,
) -> ManualStewardMappingStore:
    return CachedManualStewardMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualStewardMappingQuery:
    """Selects manual steward mappings. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualStewardMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualStewardMapping]) -> list[ManualStewardMapping]:
        matched: list[ManualStewardMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_steward_mappings(
    store: ManualStewardMappingStore,
    query: ManualStewardMappingQuery,
) -> list[ManualStewardMapping]:
    return query.apply(store.list())


@dataclass
class ManualStewardMappingReport:
    """Totals of manual steward mappings by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_manual_steward_mapping_report(
    title: str,
    items: list[ManualStewardMapping],
    clock: Clock,
) -> ManualStewardMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualStewardMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_steward_mapping(score: float) -> str:
    """Names the band a manual steward mapping score falls in."""
    if score < 22.4:
        return "medium"
    if score < 49.6:
        return "watch"
    if score < 69.6:
        return "high"
    if score < 82.0:
        return "low"
    return "elevated"


def normalize_manual_steward_mapping_code(code: str) -> str:
    """Puts a manual steward mapping code in its canonical MSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSM-"):
        return clean
    return f"MSM-{clean.replace(' ', '-')}"
