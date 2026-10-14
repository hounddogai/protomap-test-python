"""Fallback mapping records: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackMappingRecordStatus(StrEnum):
    """Where a fallback mapping record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackMappingRecord:
    """A fallback mapping record as the mapping team keeps it."""

    code: str
    name: str
    visible: bool
    region: str
    category: str
    threshold: float
    status: FallbackMappingRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMappingRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackMappingRecordStatus) -> bool:
        match self.status:
            case FallbackMappingRecordStatus.PROPOSED:
                match next_:
                    case FallbackMappingRecordStatus.REJECTED | FallbackMappingRecordStatus.WITHDRAWN:
                        return True
                return False
            case FallbackMappingRecordStatus.APPROVED:
                return next_ == FallbackMappingRecordStatus.WITHDRAWN
            case FallbackMappingRecordStatus.REJECTED:
                match next_:
                    case FallbackMappingRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMappingRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback mapping record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> FallbackMappingRecord:
        return FallbackMappingRecord(
            code=self.code,
            name=self.name,
            visible=self.visible,
            region=self.region,
            category=self.category,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_mapping_record(code: str, name: str) -> FallbackMappingRecord:
    """Starts a fallback mapping record in status proposed."""
    return FallbackMappingRecord(
        code=code,
        name=name,
        visible=False,
        region="",
        category="",
        threshold=0.0,
        status=FallbackMappingRecordStatus.PROPOSED,
    )


class FallbackMappingRecordRule(Protocol):
    """A rule a fallback mapping record must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMappingRecord) -> list[str]: ...


@dataclass
class FallbackMappingRecordRequiredNameRule:
    message: str

    def check(self, item: FallbackMappingRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMappingRecordVisibleGuardRule:
    limit: float

    def check(self, item: FallbackMappingRecord) -> list[str]:
        if item.visible and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while visible"]
        return []


@dataclass
class FallbackMappingRecordRequiredCodeRule:
    message: str

    def check(self, item: FallbackMappingRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMappingRecordNameLengthRule:
    max_length: int

    def check(self, item: FallbackMappingRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMappingRecordValidator:
    """Runs every rule of a fallback mapping record."""

    rules: list[FallbackMappingRecordRule]

    def validate(self, item: FallbackMappingRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackMappingRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMappingRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_mapping_record_validator() -> FallbackMappingRecordValidator:
    return FallbackMappingRecordValidator(
        rules=[FallbackMappingRecordRequiredNameRule(message="fallback mapping record needs this field"), FallbackMappingRecordVisibleGuardRule(limit=0.3), FallbackMappingRecordRequiredCodeRule(message="fallback mapping record needs an entry"), FallbackMappingRecordNameLengthRule(max_length=255)],
    )


class FallbackMappingRecordStore(Protocol):
    """Keeps fallback mapping records by code."""

    def find(self, code: str) -> FallbackMappingRecord | None: ...

    def save(self, item: FallbackMappingRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMappingRecord]: ...


@dataclass
class MemoryFallbackMappingRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMappingRecord]
    order: list[str]

    def find(self, code: str) -> FallbackMappingRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMappingRecord) -> None:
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

    def list(self) -> list[FallbackMappingRecord]:
        out: list[FallbackMappingRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_mapping_record_store() -> FallbackMappingRecordStore:
    return MemoryFallbackMappingRecordStore(items={}, order=[])


@dataclass
class CachedFallbackMappingRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMappingRecordStore
    entries: dict[str, FallbackMappingRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMappingRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMappingRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMappingRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMappingRecord]:
        return self.inner.list()


def new_cached_fallback_mapping_record_store(
    inner: MemoryFallbackMappingRecordStore,
    ttl: int,
    clock: Clock,
) -> FallbackMappingRecordStore:
    return CachedFallbackMappingRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMappingRecordQuery:
    """Selects fallback mapping records. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMappingRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMappingRecord]) -> list[FallbackMappingRecord]:
        matched: list[FallbackMappingRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_mapping_records(
    store: FallbackMappingRecordStore,
    query: FallbackMappingRecordQuery,
) -> list[FallbackMappingRecord]:
    return query.apply(store.list())


@dataclass
class FallbackMappingRecordView:
    """How screens and exports show a fallback mapping record."""

    code_text: str
    name: str
    visible: str
    region_text: str
    category_text: str
    threshold: str
    status_label: str


def to_fallback_mapping_record_view(item: FallbackMappingRecord) -> FallbackMappingRecordView:
    return FallbackMappingRecordView(
        code_text=item.code,
        name=truncate(item.name, 120),
        visible=f"{item.visible}",
        region_text=truncate(item.region, 120),
        category_text=item.category,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_mapping_record_views(items: list[FallbackMappingRecord]) -> list[FallbackMappingRecordView]:
    views: list[FallbackMappingRecordView] = []
    for item in items:
        views.append(to_fallback_mapping_record_view(item))
    return views


def sum_fallback_mapping_record_view(view: FallbackMappingRecordView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


@dataclass
class FallbackMappingRecordWorkflow:
    """Moves fallback mapping records through their life cycle and keeps a journal of what it did."""

    store: FallbackMappingRecordStore
    validator: FallbackMappingRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping record {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMappingRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMappingRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_fallback_mapping_record_workflow(
    store: FallbackMappingRecordStore,
    clock: Clock,
) -> FallbackMappingRecordWorkflow:
    return FallbackMappingRecordWorkflow(
        store=store,
        validator=default_fallback_mapping_record_validator(),
        clock=clock,
        journal=[],
    )


def fallback_mapping_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_fallback_mapping_record(score: float) -> str:
    """Names the band a fallback mapping record score falls in."""
    if score < 27.7:
        return "low"
    if score < 30.0:
        return "critical"
    if score < 45.9:
        return "medium"
    return "watch"
