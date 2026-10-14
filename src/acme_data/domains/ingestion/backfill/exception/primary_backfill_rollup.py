"""Primary backfill rollups: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryBackfillRollupStatus(StrEnum):
    """Where a primary backfill rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryBackfillRollup:
    """The record of a primary backfill rollup and its current status."""

    code: str
    label: str
    version: int
    ratio: float
    partition: str
    accuracy: float
    source: str
    approved: bool
    status: PrimaryBackfillRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBackfillRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBackfillRollupStatus) -> bool:
        match self.status:
            case PrimaryBackfillRollupStatus.CREATED:
                match next_:
                    case PrimaryBackfillRollupStatus.VALIDATED | PrimaryBackfillRollupStatus.PUBLISHED:
                        return True
                return False
            case PrimaryBackfillRollupStatus.VALIDATED:
                match next_:
                    case PrimaryBackfillRollupStatus.PUBLISHED | PrimaryBackfillRollupStatus.RETIRED:
                        return True
                return False
            case PrimaryBackfillRollupStatus.PUBLISHED:
                match next_:
                    case PrimaryBackfillRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBackfillRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary backfill rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'primary backfill rollup'} {self.code}"

    def net_total(self) -> float:
        return round(self.accuracy + float(self.version), 2)

    def copy(self) -> PrimaryBackfillRollup:
        return PrimaryBackfillRollup(
            code=self.code,
            label=self.label,
            version=self.version,
            ratio=self.ratio,
            partition=self.partition,
            accuracy=self.accuracy,
            source=self.source,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_backfill_rollup(code: str, label: str) -> PrimaryBackfillRollup:
    """Starts a primary backfill rollup in status created."""
    return PrimaryBackfillRollup(
        code=code,
        label=label,
        version=0,
        ratio=0.0,
        partition="",
        accuracy=0.0,
        source="",
        approved=False,
        status=PrimaryBackfillRollupStatus.CREATED,
    )


class PrimaryBackfillRollupRule(Protocol):
    """A rule a primary backfill rollup must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBackfillRollup) -> list[str]: ...


@dataclass
class PrimaryBackfillRollupPartitionLengthRule:
    max_length: int

    def check(self, item: PrimaryBackfillRollup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBackfillRollupAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryBackfillRollup) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryBackfillRollupCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryBackfillRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBackfillRollupValidator:
    """Runs every rule of a primary backfill rollup."""

    rules: list[PrimaryBackfillRollupRule]

    def validate(self, item: PrimaryBackfillRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryBackfillRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBackfillRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_backfill_rollup_validator() -> PrimaryBackfillRollupValidator:
    return PrimaryBackfillRollupValidator(
        rules=[PrimaryBackfillRollupPartitionLengthRule(max_length=16), PrimaryBackfillRollupAccuracyRangeRule(min=7.3, max=934.0), PrimaryBackfillRollupCodeLengthRule(max_length=16)],
    )


class PrimaryBackfillRollupStore(Protocol):
    """Keeps primary backfill rollups by code."""

    def find(self, code: str) -> PrimaryBackfillRollup | None: ...

    def save(self, item: PrimaryBackfillRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBackfillRollup]: ...


@dataclass
class MemoryPrimaryBackfillRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBackfillRollup]
    order: list[str]

    def find(self, code: str) -> PrimaryBackfillRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBackfillRollup) -> None:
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

    def list(self) -> list[PrimaryBackfillRollup]:
        out: list[PrimaryBackfillRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_backfill_rollup_store() -> PrimaryBackfillRollupStore:
    return MemoryPrimaryBackfillRollupStore(items={}, order=[])


@dataclass
class CachedPrimaryBackfillRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBackfillRollupStore
    entries: dict[str, PrimaryBackfillRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBackfillRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBackfillRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBackfillRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBackfillRollup]:
        return self.inner.list()


def new_cached_primary_backfill_rollup_store(
    inner: MemoryPrimaryBackfillRollupStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBackfillRollupStore:
    return CachedPrimaryBackfillRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryBackfillRollupQuery:
    """Selects primary backfill rollups. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBackfillRollup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBackfillRollup]) -> list[PrimaryBackfillRollup]:
        matched: list[PrimaryBackfillRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_backfill_rollups(
    store: PrimaryBackfillRollupStore,
    query: PrimaryBackfillRollupQuery,
) -> list[PrimaryBackfillRollup]:
    return query.apply(store.list())


def primary_backfill_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def primary_backfill_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52250.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52250.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_backfill_rollup_code(code: str) -> str:
    """Puts a primary backfill rollup code in its canonical PBR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBR-"):
        return clean
    return f"PBR-{clean.replace(' ', '-')}"
