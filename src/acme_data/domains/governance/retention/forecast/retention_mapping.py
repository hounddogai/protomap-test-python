"""Retention mappings: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.agreement.consent_agreement import normalize_consent_agreement_code
from acme_data.domains.governance.consent.agreement.consent_snapshot import ConsentSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionMappingStatus(StrEnum):
    """Where a retention mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RetentionMapping:
    """The record of a retention mapping and its current status."""

    code: str
    name: str
    starts_at: int
    archived: bool
    model_id: str
    margin: float
    feature_name: str
    ends_at: int
    status: RetentionMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RetentionMappingStatus) -> bool:
        match self.status:
            case RetentionMappingStatus.PLANNED:
                match next_:
                    case RetentionMappingStatus.SCHEDULED | RetentionMappingStatus.IN_PROGRESS:
                        return True
                return False
            case RetentionMappingStatus.SCHEDULED:
                match next_:
                    case RetentionMappingStatus.IN_PROGRESS | RetentionMappingStatus.COMPLETED:
                        return True
                return False
            case RetentionMappingStatus.IN_PROGRESS:
                return next_ == RetentionMappingStatus.COMPLETED or next_ == RetentionMappingStatus.CANCELLED
            case RetentionMappingStatus.COMPLETED:
                match next_:
                    case RetentionMappingStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'retention mapping'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.ends_at) * float(self.starts_at), 2)

    def copy(self) -> RetentionMapping:
        return RetentionMapping(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            archived=self.archived,
            model_id=self.model_id,
            margin=self.margin,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_mapping(code: str, name: str) -> RetentionMapping:
    """Starts a retention mapping in status planned."""
    return RetentionMapping(
        code=code,
        name=name,
        starts_at=0,
        archived=False,
        model_id="",
        margin=0.0,
        feature_name="",
        ends_at=0,
        status=RetentionMappingStatus.PLANNED,
    )


class RetentionMappingRule(Protocol):
    """A rule a retention mapping must pass. Check returns its problems, or none."""

    def check(self, item: RetentionMapping) -> list[str]: ...


@dataclass
class RetentionMappingNameLengthRule:
    max_length: int

    def check(self, item: RetentionMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionMappingRequiredCodeRule:
    message: str

    def check(self, item: RetentionMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionMappingCodePrefixRule:
    prefix: str

    def check(self, item: RetentionMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionMappingEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionMapping) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class RetentionMappingStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionMapping) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RetentionMappingModelIdLengthRule:
    max_length: int

    def check(self, item: RetentionMapping) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionMappingValidator:
    """Runs every rule of a retention mapping."""

    rules: list[RetentionMappingRule]

    def validate(self, item: RetentionMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_mapping_validator() -> RetentionMappingValidator:
    return RetentionMappingValidator(
        rules=[RetentionMappingNameLengthRule(max_length=32), RetentionMappingRequiredCodeRule(message="retention mapping needs a value"), RetentionMappingCodePrefixRule(prefix="X"), RetentionMappingEndsAtRangeRule(min=80, max=1000), RetentionMappingStartsAtRangeRule(min=64, max=120), RetentionMappingModelIdLengthRule(max_length=16)],
    )


class RetentionMappingStore(Protocol):
    """Keeps retention mappings by code."""

    def find(self, code: str) -> RetentionMapping | None: ...

    def save(self, item: RetentionMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionMapping]: ...


@dataclass
class MemoryRetentionMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionMapping]
    order: list[str]

    def find(self, code: str) -> RetentionMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionMapping) -> None:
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

    def list(self) -> list[RetentionMapping]:
        out: list[RetentionMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_mapping_store() -> RetentionMappingStore:
    return MemoryRetentionMappingStore(items={}, order=[])


@dataclass
class CachedRetentionMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionMappingStore
    entries: dict[str, RetentionMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionMapping]:
        return self.inner.list()


def new_cached_retention_mapping_store(
    inner: MemoryRetentionMappingStore,
    ttl: int,
    clock: Clock,
) -> RetentionMappingStore:
    return CachedRetentionMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionMappingQuery:
    """Selects retention mappings. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionMapping]) -> list[RetentionMapping]:
        matched: list[RetentionMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_mappings(store: RetentionMappingStore, query: RetentionMappingQuery) -> list[RetentionMapping]:
    return query.apply(store.list())


@dataclass
class RetentionMappingReport:
    """Totals of retention mappings by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_retention_mapping_report(
    title: str,
    items: list[RetentionMapping],
    clock: Clock,
) -> RetentionMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return RetentionMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionMappingCoordinator:
    """Moves retention mappings through their life cycle and keeps a journal of what it did."""

    store: RetentionMappingStore
    validator: RetentionMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_retention_mapping_coordinator(store: RetentionMappingStore, clock: Clock) -> RetentionMappingCoordinator:
    return RetentionMappingCoordinator(
        store=store,
        validator=default_retention_mapping_validator(),
        clock=clock,
        journal=[],
    )


def normalize_retention_mapping_code(code: str) -> str:
    """Puts a retention mapping code in its canonical RM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RM-"):
        return clean
    return f"RM-{clean.replace(' ', '-')}"


def merge_retention_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3563.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3563.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_consent_snapshots_for_mapping(items: list[ConsentSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_retention_mappings_from_snapshot(items: list[ConsentSnapshot]) -> list[RetentionMapping]:
    out: list[RetentionMapping] = []
    for item in items:
        derived = new_retention_mapping(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_retention_mapping(item: RetentionMapping) -> str:
    return normalize_consent_agreement_code(item.code)
