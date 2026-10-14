"""Strict retention estimates: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StrictRetentionEstimateStatus(StrEnum):
    """Where a strict retention estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictRetentionEstimate:
    """A strict retention estimate. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    version: int
    dataset_id: str
    score: float
    ends_at: int
    label: str
    notes: str
    created_at: int
    status: StrictRetentionEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRetentionEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictRetentionEstimateStatus) -> bool:
        match self.status:
            case StrictRetentionEstimateStatus.CREATED:
                return next_ == StrictRetentionEstimateStatus.PUBLISHED or next_ == StrictRetentionEstimateStatus.RETIRED
            case StrictRetentionEstimateStatus.VALIDATED:
                match next_:
                    case StrictRetentionEstimateStatus.PUBLISHED:
                        return True
                return False
            case StrictRetentionEstimateStatus.PUBLISHED:
                return next_ == StrictRetentionEstimateStatus.RETIRED
        return False

    def move_to(self, next_: StrictRetentionEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict retention estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'strict retention estimate'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.created_at) * float(self.version), 2)

    def copy(self) -> StrictRetentionEstimate:
        return StrictRetentionEstimate(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            version=self.version,
            dataset_id=self.dataset_id,
            score=self.score,
            ends_at=self.ends_at,
            label=self.label,
            notes=self.notes,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_retention_estimate(code: str, title: str) -> StrictRetentionEstimate:
    """Starts a strict retention estimate in status created."""
    return StrictRetentionEstimate(
        code=code,
        title=title,
        checksum="",
        version=0,
        dataset_id="",
        score=0.0,
        ends_at=0,
        label="",
        notes="",
        created_at=0,
        status=StrictRetentionEstimateStatus.CREATED,
    )


class StrictRetentionEstimateRule(Protocol):
    """A rule a strict retention estimate must pass. Check returns its problems, or none."""

    def check(self, item: StrictRetentionEstimate) -> list[str]: ...


@dataclass
class StrictRetentionEstimateEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictRetentionEstimate) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictRetentionEstimateRequiredDatasetIdRule:
    message: str

    def check(self, item: StrictRetentionEstimate) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionEstimateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictRetentionEstimate) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictRetentionEstimateRequiredTitleRule:
    message: str

    def check(self, item: StrictRetentionEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionEstimateValidator:
    """Runs every rule of a strict retention estimate."""

    rules: list[StrictRetentionEstimateRule]

    def validate(self, item: StrictRetentionEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictRetentionEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRetentionEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_retention_estimate_validator() -> StrictRetentionEstimateValidator:
    return StrictRetentionEstimateValidator(
        rules=[StrictRetentionEstimateEndsAtRangeRule(min=80, max=120), StrictRetentionEstimateRequiredDatasetIdRule(message="strict retention estimate needs an entry"), StrictRetentionEstimateCreatedAtRangeRule(min=64, max=120), StrictRetentionEstimateRequiredTitleRule(message="strict retention estimate needs an entry")],
    )


class StrictRetentionEstimateStore(Protocol):
    """Keeps strict retention estimates by code."""

    def find(self, code: str) -> StrictRetentionEstimate | None: ...

    def save(self, item: StrictRetentionEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRetentionEstimate]: ...


@dataclass
class MemoryStrictRetentionEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRetentionEstimate]
    order: list[str]

    def find(self, code: str) -> StrictRetentionEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRetentionEstimate) -> None:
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

    def list(self) -> list[StrictRetentionEstimate]:
        out: list[StrictRetentionEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_retention_estimate_store() -> StrictRetentionEstimateStore:
    return MemoryStrictRetentionEstimateStore(items={}, order=[])


@dataclass
class CachedStrictRetentionEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRetentionEstimateStore
    entries: dict[str, StrictRetentionEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRetentionEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRetentionEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRetentionEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRetentionEstimate]:
        return self.inner.list()


def new_cached_strict_retention_estimate_store(
    inner: MemoryStrictRetentionEstimateStore,
    ttl: int,
    clock: Clock,
) -> StrictRetentionEstimateStore:
    return CachedStrictRetentionEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictRetentionEstimateQuery:
    """Selects strict retention estimates. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRetentionEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRetentionEstimate]) -> list[StrictRetentionEstimate]:
        matched: list[StrictRetentionEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_retention_estimates(
    store: StrictRetentionEstimateStore,
    query: StrictRetentionEstimateQuery,
) -> list[StrictRetentionEstimate]:
    return query.apply(store.list())


@dataclass
class StrictRetentionEstimateService:
    """Moves strict retention estimates through their life cycle and keeps a journal of what it did."""

    store: StrictRetentionEstimateStore
    validator: StrictRetentionEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictRetentionEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictRetentionEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_strict_retention_estimate_service(
    store: StrictRetentionEstimateStore,
    clock: Clock,
) -> StrictRetentionEstimateService:
    return StrictRetentionEstimateService(
        store=store,
        validator=default_strict_retention_estimate_validator(),
        clock=clock,
        journal=[],
    )


def strict_retention_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_retention_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60813.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60813.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_retention_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
