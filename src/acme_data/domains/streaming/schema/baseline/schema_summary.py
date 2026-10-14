"""Schema summaries: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.exception.pending_replay_exception import PendingReplayException
from acme_data.domains.streaming.replay.exception.tiered_replay_ledger import tiered_replay_ledger_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class SchemaSummaryStatus(StrEnum):
    """Where a schema summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaSummary:
    """A schema summary as the schema team keeps it."""

    code: str
    name: str
    active: bool
    description: str
    dataset_id: str
    accuracy: float
    limit: int
    phone: str
    weight: float
    sample_rate: float
    currency: str
    status: SchemaSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaSummaryStatus) -> bool:
        match self.status:
            case SchemaSummaryStatus.DRAFT:
                match next_:
                    case SchemaSummaryStatus.PENDING | SchemaSummaryStatus.SUSPENDED:
                        return True
                return False
            case SchemaSummaryStatus.PENDING:
                match next_:
                    case SchemaSummaryStatus.SUSPENDED:
                        return True
                return False
            case SchemaSummaryStatus.ACTIVE:
                return next_ == SchemaSummaryStatus.CLOSED
            case SchemaSummaryStatus.SUSPENDED:
                return next_ == SchemaSummaryStatus.CLOSED
        return False

    def move_to(self, next_: SchemaSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema summary'} {self.code}"

    def projected_total(self) -> float:
        return round(self.sample_rate + self.weight, 2)

    def copy(self) -> SchemaSummary:
        return SchemaSummary(
            code=self.code,
            name=self.name,
            active=self.active,
            description=self.description,
            dataset_id=self.dataset_id,
            accuracy=self.accuracy,
            limit=self.limit,
            phone=self.phone,
            weight=self.weight,
            sample_rate=self.sample_rate,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_summary(code: str, name: str) -> SchemaSummary:
    """Starts a schema summary in status draft."""
    return SchemaSummary(
        code=code,
        name=name,
        active=False,
        description="",
        dataset_id="",
        accuracy=0.0,
        limit=0,
        phone="",
        weight=0.0,
        sample_rate=0.0,
        currency="",
        status=SchemaSummaryStatus.DRAFT,
    )


class SchemaSummaryRule(Protocol):
    """A rule a schema summary must pass. Check returns its problems, or none."""

    def check(self, item: SchemaSummary) -> list[str]: ...


@dataclass
class SchemaSummaryRequiredDescriptionRule:
    message: str

    def check(self, item: SchemaSummary) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaSummaryRequiredNameRule:
    message: str

    def check(self, item: SchemaSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaSummaryDescriptionLengthRule:
    max_length: int

    def check(self, item: SchemaSummary) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaSummaryDatasetIdLengthRule:
    max_length: int

    def check(self, item: SchemaSummary) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaSummaryNameLengthRule:
    max_length: int

    def check(self, item: SchemaSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaSummaryValidator:
    """Runs every rule of a schema summary."""

    rules: list[SchemaSummaryRule]

    def validate(self, item: SchemaSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_summary_validator() -> SchemaSummaryValidator:
    return SchemaSummaryValidator(
        rules=[SchemaSummaryRequiredDescriptionRule(message="schema summary needs this field"), SchemaSummaryRequiredNameRule(message="schema summary needs this field"), SchemaSummaryDescriptionLengthRule(max_length=1000), SchemaSummaryDatasetIdLengthRule(max_length=120), SchemaSummaryNameLengthRule(max_length=32)],
    )


class SchemaSummaryStore(Protocol):
    """Keeps schema summaries by code."""

    def find(self, code: str) -> SchemaSummary | None: ...

    def save(self, item: SchemaSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaSummary]: ...


@dataclass
class MemorySchemaSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaSummary]
    order: list[str]

    def find(self, code: str) -> SchemaSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaSummary) -> None:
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

    def list(self) -> list[SchemaSummary]:
        out: list[SchemaSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_summary_store() -> SchemaSummaryStore:
    return MemorySchemaSummaryStore(items={}, order=[])


@dataclass
class CachedSchemaSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaSummaryStore
    entries: dict[str, SchemaSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaSummary]:
        return self.inner.list()


def new_cached_schema_summary_store(inner: MemorySchemaSummaryStore, ttl: int, clock: Clock) -> SchemaSummaryStore:
    return CachedSchemaSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaSummaryQuery:
    """Selects schema summaries. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaSummary]) -> list[SchemaSummary]:
        matched: list[SchemaSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_summaries(store: SchemaSummaryStore, query: SchemaSummaryQuery) -> list[SchemaSummary]:
    return query.apply(store.list())


@dataclass
class SchemaSummaryDesk:
    """Moves schema summaries through their life cycle and keeps a journal of what it did."""

    store: SchemaSummaryStore
    validator: SchemaSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_schema_summary_desk(store: SchemaSummaryStore, clock: Clock) -> SchemaSummaryDesk:
    return SchemaSummaryDesk(store=store, validator=default_schema_summary_validator(), clock=clock, journal=[])


def schema_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17215.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17215.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schema_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schema_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def schema_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_pending_replay_exceptions_for_summary(items: list[PendingReplayException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_schema_summaries_from_exception(items: list[PendingReplayException]) -> list[SchemaSummary]:
    out: list[SchemaSummary] = []
    for item in items:
        derived = new_schema_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_schema_summary(item: SchemaSummary) -> str:
    return tiered_replay_ledger_bucket(item.projected_total())
