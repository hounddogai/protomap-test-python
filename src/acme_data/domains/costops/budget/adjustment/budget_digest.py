"""Budget digests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class BudgetDigestStatus(StrEnum):
    """Where a budget digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BudgetDigest:
    """The record of a budget digest and its current status."""

    code: str
    label: str
    null_ratio: float
    timezone: str
    minimum: float
    dataset_id: str
    limit: int
    weight: float
    row_count: int
    category: str
    notes: str
    status: BudgetDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BudgetDigestStatus) -> bool:
        match self.status:
            case BudgetDigestStatus.IDLE:
                return next_ == BudgetDigestStatus.READY
            case BudgetDigestStatus.WARMING:
                return next_ == BudgetDigestStatus.DRAINING
            case BudgetDigestStatus.READY:
                return next_ == BudgetDigestStatus.DRAINING or next_ == BudgetDigestStatus.STOPPED
            case BudgetDigestStatus.DRAINING:
                match next_:
                    case BudgetDigestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'budget digest'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.row_count) + float(self.limit), 2)

    def copy(self) -> BudgetDigest:
        return BudgetDigest(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            timezone=self.timezone,
            minimum=self.minimum,
            dataset_id=self.dataset_id,
            limit=self.limit,
            weight=self.weight,
            row_count=self.row_count,
            category=self.category,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_budget_digest(code: str, label: str) -> BudgetDigest:
    """Starts a budget digest in status idle."""
    return BudgetDigest(
        code=code,
        label=label,
        null_ratio=0.0,
        timezone="",
        minimum=0.0,
        dataset_id="",
        limit=0,
        weight=0.0,
        row_count=0,
        category="",
        notes="",
        status=BudgetDigestStatus.IDLE,
    )


class BudgetDigestRule(Protocol):
    """A rule a budget digest must pass. Check returns its problems, or none."""

    def check(self, item: BudgetDigest) -> list[str]: ...


@dataclass
class BudgetDigestRequiredLabelRule:
    message: str

    def check(self, item: BudgetDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetDigestRequiredCodeRule:
    message: str

    def check(self, item: BudgetDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetDigestLabelLengthRule:
    max_length: int

    def check(self, item: BudgetDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetDigestValidator:
    """Runs every rule of a budget digest."""

    rules: list[BudgetDigestRule]

    def validate(self, item: BudgetDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_digest_validator() -> BudgetDigestValidator:
    return BudgetDigestValidator(
        rules=[BudgetDigestRequiredLabelRule(message="budget digest needs this field"), BudgetDigestRequiredCodeRule(message="budget digest needs this field"), BudgetDigestLabelLengthRule(max_length=3600)],
    )


class BudgetDigestStore(Protocol):
    """Keeps budget digests by code."""

    def find(self, code: str) -> BudgetDigest | None: ...

    def save(self, item: BudgetDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetDigest]: ...


@dataclass
class MemoryBudgetDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetDigest]
    order: list[str]

    def find(self, code: str) -> BudgetDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetDigest) -> None:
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

    def list(self) -> list[BudgetDigest]:
        out: list[BudgetDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_digest_store() -> BudgetDigestStore:
    return MemoryBudgetDigestStore(items={}, order=[])


@dataclass
class CachedBudgetDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetDigestStore
    entries: dict[str, BudgetDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetDigest]:
        return self.inner.list()


def new_cached_budget_digest_store(inner: MemoryBudgetDigestStore, ttl: int, clock: Clock) -> BudgetDigestStore:
    return CachedBudgetDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetDigestQuery:
    """Selects budget digests. Empty fields match all."""

    category: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetDigest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetDigest]) -> list[BudgetDigest]:
        matched: list[BudgetDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_digests(store: BudgetDigestStore, query: BudgetDigestQuery) -> list[BudgetDigest]:
    return query.apply(store.list())


def classify_budget_digest(score: float) -> str:
    """Names the band a budget digest score falls in."""
    if score < 72.4:
        return "high"
    if score < 74.3:
        return "critical"
    return "watch"


def normalize_budget_digest_code(code: str) -> str:
    """Puts a budget digest code in its canonical BD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BD-"):
        return clean
    return f"BD-{clean.replace(' ', '-')}"


def budget_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
