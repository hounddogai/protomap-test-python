"""Pending dimension variances: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingDimensionVarianceStatus(StrEnum):
    """Where a pending dimension variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingDimensionVariance:
    """A pending dimension variance as the dimension team keeps it."""

    code: str
    name: str
    unit: str
    revision: int
    description: str
    schema_version: int
    summary: str
    partition: str
    archived: bool
    status: PendingDimensionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDimensionVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingDimensionVarianceStatus) -> bool:
        match self.status:
            case PendingDimensionVarianceStatus.DRAFT:
                match next_:
                    case PendingDimensionVarianceStatus.PENDING | PendingDimensionVarianceStatus.CLOSED:
                        return True
                return False
            case PendingDimensionVarianceStatus.PENDING:
                return next_ == PendingDimensionVarianceStatus.SUSPENDED or next_ == PendingDimensionVarianceStatus.CLOSED
            case PendingDimensionVarianceStatus.ACTIVE:
                return next_ == PendingDimensionVarianceStatus.CLOSED
            case PendingDimensionVarianceStatus.SUSPENDED:
                match next_:
                    case PendingDimensionVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDimensionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dimension variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'pending dimension variance'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.revision) * float(self.schema_version), 2)

    def copy(self) -> PendingDimensionVariance:
        return PendingDimensionVariance(
            code=self.code,
            name=self.name,
            unit=self.unit,
            revision=self.revision,
            description=self.description,
            schema_version=self.schema_version,
            summary=self.summary,
            partition=self.partition,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_dimension_variance(code: str, name: str) -> PendingDimensionVariance:
    """Starts a pending dimension variance in status draft."""
    return PendingDimensionVariance(
        code=code,
        name=name,
        unit="",
        revision=0,
        description="",
        schema_version=0,
        summary="",
        partition="",
        archived=False,
        status=PendingDimensionVarianceStatus.DRAFT,
    )


class PendingDimensionVarianceRule(Protocol):
    """A rule a pending dimension variance must pass. Check returns its problems, or none."""

    def check(self, item: PendingDimensionVariance) -> list[str]: ...


@dataclass
class PendingDimensionVarianceArchivedGuardRule:
    limit: int

    def check(self, item: PendingDimensionVariance) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingDimensionVarianceSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PendingDimensionVariance) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PendingDimensionVarianceNameLengthRule:
    max_length: int

    def check(self, item: PendingDimensionVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDimensionVarianceRequiredDescriptionRule:
    message: str

    def check(self, item: PendingDimensionVariance) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDimensionVarianceRequiredNameRule:
    message: str

    def check(self, item: PendingDimensionVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDimensionVarianceValidator:
    """Runs every rule of a pending dimension variance."""

    rules: list[PendingDimensionVarianceRule]

    def validate(self, item: PendingDimensionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDimensionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDimensionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dimension_variance_validator() -> PendingDimensionVarianceValidator:
    return PendingDimensionVarianceValidator(
        rules=[PendingDimensionVarianceArchivedGuardRule(limit=16), PendingDimensionVarianceSchemaVersionRangeRule(min=64, max=120), PendingDimensionVarianceNameLengthRule(max_length=32), PendingDimensionVarianceRequiredDescriptionRule(message="pending dimension variance needs a value"), PendingDimensionVarianceRequiredNameRule(message="pending dimension variance needs an entry")],
    )


class PendingDimensionVarianceStore(Protocol):
    """Keeps pending dimension variances by code."""

    def find(self, code: str) -> PendingDimensionVariance | None: ...

    def save(self, item: PendingDimensionVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDimensionVariance]: ...


@dataclass
class MemoryPendingDimensionVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDimensionVariance]
    order: list[str]

    def find(self, code: str) -> PendingDimensionVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDimensionVariance) -> None:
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

    def list(self) -> list[PendingDimensionVariance]:
        out: list[PendingDimensionVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_dimension_variance_store() -> PendingDimensionVarianceStore:
    return MemoryPendingDimensionVarianceStore(items={}, order=[])


@dataclass
class CachedPendingDimensionVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDimensionVarianceStore
    entries: dict[str, PendingDimensionVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDimensionVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDimensionVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDimensionVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDimensionVariance]:
        return self.inner.list()


def new_cached_pending_dimension_variance_store(
    inner: MemoryPendingDimensionVarianceStore,
    ttl: int,
    clock: Clock,
) -> PendingDimensionVarianceStore:
    return CachedPendingDimensionVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDimensionVarianceQuery:
    """Selects pending dimension variances. Empty fields match all."""

    unit: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDimensionVariance) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDimensionVariance]) -> list[PendingDimensionVariance]:
        matched: list[PendingDimensionVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_dimension_variances(
    store: PendingDimensionVarianceStore,
    query: PendingDimensionVarianceQuery,
) -> list[PendingDimensionVariance]:
    return query.apply(store.list())


@dataclass
class PendingDimensionVarianceReport:
    """Totals of pending dimension variances by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_pending_dimension_variance_report(
    title: str,
    items: list[PendingDimensionVariance],
    clock: Clock,
) -> PendingDimensionVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingDimensionVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingDimensionVarianceDesk:
    """Moves pending dimension variances through their life cycle and keeps a journal of what it did."""

    store: PendingDimensionVarianceStore
    validator: PendingDimensionVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dimension variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingDimensionVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dimension variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingDimensionVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_pending_dimension_variance_desk(
    store: PendingDimensionVarianceStore,
    clock: Clock,
) -> PendingDimensionVarianceDesk:
    return PendingDimensionVarianceDesk(
        store=store,
        validator=default_pending_dimension_variance_validator(),
        clock=clock,
        journal=[],
    )


def classify_pending_dimension_variance(score: float) -> str:
    """Names the band a pending dimension variance score falls in."""
    if score < 2.7:
        return "medium"
    if score < 7.6:
        return "critical"
    if score < 88.0:
        return "ok"
    return "low"


def pending_dimension_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def pending_dimension_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
