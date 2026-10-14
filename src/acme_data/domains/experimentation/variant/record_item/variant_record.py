"""Variant records: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.manifests.analysis_manifest import (
    AnalysisManifest,
    analysis_manifest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class VariantRecordStatus(StrEnum):
    """Where a variant record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class VariantRecord:
    """A variant record. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    external_ref: str
    floor_value: float
    amount: float
    archived: bool
    owner_team: str
    category: str
    status: VariantRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: VariantRecordStatus) -> bool:
        match self.status:
            case VariantRecordStatus.DRAFT:
                return next_ == VariantRecordStatus.ACTIVE
            case VariantRecordStatus.PENDING:
                match next_:
                    case VariantRecordStatus.ACTIVE | VariantRecordStatus.SUSPENDED:
                        return True
                return False
            case VariantRecordStatus.ACTIVE:
                return next_ == VariantRecordStatus.SUSPENDED or next_ == VariantRecordStatus.CLOSED
            case VariantRecordStatus.SUSPENDED:
                match next_:
                    case VariantRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.ends_at) * self.amount, 2)

    def copy(self) -> VariantRecord:
        return VariantRecord(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            amount=self.amount,
            archived=self.archived,
            owner_team=self.owner_team,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_variant_record(code: str, title: str) -> VariantRecord:
    """Starts a variant record in status draft."""
    return VariantRecord(
        code=code,
        title=title,
        ends_at=0,
        external_ref="",
        floor_value=0.0,
        amount=0.0,
        archived=False,
        owner_team="",
        category="",
        status=VariantRecordStatus.DRAFT,
    )


class VariantRecordRule(Protocol):
    """A rule a variant record must pass. Check returns its problems, or none."""

    def check(self, item: VariantRecord) -> list[str]: ...


@dataclass
class VariantRecordOwnerTeamLengthRule:
    max_length: int

    def check(self, item: VariantRecord) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantRecordEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: VariantRecord) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantRecordCodeLengthRule:
    max_length: int

    def check(self, item: VariantRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantRecordRequiredExternalRefRule:
    message: str

    def check(self, item: VariantRecord) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantRecordTitleLengthRule:
    max_length: int

    def check(self, item: VariantRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantRecordValidator:
    """Runs every rule of a variant record."""

    rules: list[VariantRecordRule]

    def validate(self, item: VariantRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_record_validator() -> VariantRecordValidator:
    return VariantRecordValidator(
        rules=[VariantRecordOwnerTeamLengthRule(max_length=120), VariantRecordEndsAtRangeRule(min=16, max=80), VariantRecordCodeLengthRule(max_length=16), VariantRecordRequiredExternalRefRule(message="variant record needs a value"), VariantRecordTitleLengthRule(max_length=120)],
    )


class VariantRecordStore(Protocol):
    """Keeps variant records by code."""

    def find(self, code: str) -> VariantRecord | None: ...

    def save(self, item: VariantRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantRecord]: ...


@dataclass
class MemoryVariantRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantRecord]
    order: list[str]

    def find(self, code: str) -> VariantRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantRecord) -> None:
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

    def list(self) -> list[VariantRecord]:
        out: list[VariantRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_record_store() -> VariantRecordStore:
    return MemoryVariantRecordStore(items={}, order=[])


@dataclass
class CachedVariantRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantRecordStore
    entries: dict[str, VariantRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantRecord]:
        return self.inner.list()


def new_cached_variant_record_store(inner: MemoryVariantRecordStore, ttl: int, clock: Clock) -> VariantRecordStore:
    return CachedVariantRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantRecordQuery:
    """Selects variant records. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantRecord]) -> list[VariantRecord]:
        matched: list[VariantRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_records(store: VariantRecordStore, query: VariantRecordQuery) -> list[VariantRecord]:
    return query.apply(store.list())


class VariantRecordStep(Protocol):
    """One step of the variant record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantRecord, value: float) -> float: ...


@dataclass
class RoundingVariantRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamVariantRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: VariantRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredVariantRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class VariantRecordEngine:
    """Runs the variant record steps in order and keeps a trace of each."""

    steps: list[VariantRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantRecord) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_record_engine() -> VariantRecordEngine:
    return VariantRecordEngine(
        steps=[RoundingVariantRecordAdjuster(step=0.25), OwnerTeamVariantRecordAdjuster(factors={"north": 0.9, "online": 1.23, "central": 1.0}), TieredVariantRecordAdjuster(bounds=[4286.0, 5186.0, 5928.0, 6205.0], rates=[0.95, 0.94, 0.94, 0.93])],
        trace=[],
        floor=4.2,
        ceiling=30578.1,
    )


@dataclass
class VariantRecordDesk:
    """Moves variant records through their life cycle and keeps a journal of what it did."""

    store: VariantRecordStore
    validator: VariantRecordValidator
    clock: Clock
    journal: list[str]
    engine: VariantRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant record {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_variant_record_desk(store: VariantRecordStore, clock: Clock) -> VariantRecordDesk:
    return VariantRecordDesk(
        store=store,
        validator=default_variant_record_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_record_engine(),
    )


def variant_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26621.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26621.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_variant_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def variant_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_analysis_manifests_for_record(items: list[AnalysisManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_variant_records_from_manifest(items: list[AnalysisManifest]) -> list[VariantRecord]:
    out: list[VariantRecord] = []
    for item in items:
        derived = new_variant_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_variant_record(item: VariantRecord) -> str:
    return analysis_manifest_bucket(item.net_total())
