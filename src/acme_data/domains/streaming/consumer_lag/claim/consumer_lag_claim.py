"""Consumer lag claims: the record, its validation rules, stores, reports, workflow, and policies."""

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


class ConsumerLagClaimStatus(StrEnum):
    """Where a consumer lag claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsumerLagClaim:
    """A consumer lag claim. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    updated_at: int
    description: str
    pinned: bool
    limit: int
    status: ConsumerLagClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagClaimStatus) -> bool:
        match self.status:
            case ConsumerLagClaimStatus.PLANNED:
                match next_:
                    case ConsumerLagClaimStatus.IN_PROGRESS | ConsumerLagClaimStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagClaimStatus.SCHEDULED:
                return next_ == ConsumerLagClaimStatus.COMPLETED
            case ConsumerLagClaimStatus.IN_PROGRESS:
                match next_:
                    case ConsumerLagClaimStatus.COMPLETED | ConsumerLagClaimStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagClaimStatus.COMPLETED:
                match next_:
                    case ConsumerLagClaimStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.limit) - float(self.quantity), 2)

    def copy(self) -> ConsumerLagClaim:
        return ConsumerLagClaim(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            updated_at=self.updated_at,
            description=self.description,
            pinned=self.pinned,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_claim(code: str, title: str) -> ConsumerLagClaim:
    """Starts a consumer lag claim in status planned."""
    return ConsumerLagClaim(
        code=code,
        title=title,
        quantity=0,
        updated_at=0,
        description="",
        pinned=False,
        limit=0,
        status=ConsumerLagClaimStatus.PLANNED,
    )


class ConsumerLagClaimRule(Protocol):
    """A rule a consumer lag claim must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagClaim) -> list[str]: ...


@dataclass
class ConsumerLagClaimDescriptionLengthRule:
    max_length: int

    def check(self, item: ConsumerLagClaim) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagClaimPinnedGuardRule:
    limit: int

    def check(self, item: ConsumerLagClaim) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ConsumerLagClaimRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagClaimRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagClaimValidator:
    """Runs every rule of a consumer lag claim."""

    rules: list[ConsumerLagClaimRule]

    def validate(self, item: ConsumerLagClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_claim_validator() -> ConsumerLagClaimValidator:
    return ConsumerLagClaimValidator(
        rules=[ConsumerLagClaimDescriptionLengthRule(max_length=64), ConsumerLagClaimPinnedGuardRule(limit=255), ConsumerLagClaimRequiredTitleRule(message="consumer lag claim needs a value"), ConsumerLagClaimRequiredCodeRule(message="consumer lag claim needs an entry")],
    )


class ConsumerLagClaimStore(Protocol):
    """Keeps consumer lag claims by code."""

    def find(self, code: str) -> ConsumerLagClaim | None: ...

    def save(self, item: ConsumerLagClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagClaim]: ...


@dataclass
class MemoryConsumerLagClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagClaim]
    order: list[str]

    def find(self, code: str) -> ConsumerLagClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagClaim) -> None:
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

    def list(self) -> list[ConsumerLagClaim]:
        out: list[ConsumerLagClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_claim_store() -> ConsumerLagClaimStore:
    return MemoryConsumerLagClaimStore(items={}, order=[])


@dataclass
class CachedConsumerLagClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagClaimStore
    entries: dict[str, ConsumerLagClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagClaim]:
        return self.inner.list()


def new_cached_consumer_lag_claim_store(
    inner: MemoryConsumerLagClaimStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagClaimStore:
    return CachedConsumerLagClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagClaimQuery:
    """Selects consumer lag claims. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagClaim]) -> list[ConsumerLagClaim]:
        matched: list[ConsumerLagClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_claims(store: ConsumerLagClaimStore, query: ConsumerLagClaimQuery) -> list[ConsumerLagClaim]:
    return query.apply(store.list())


@dataclass
class ConsumerLagClaimReport:
    """Totals of consumer lag claims by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_consumer_lag_claim_report(
    title: str,
    items: list[ConsumerLagClaim],
    clock: Clock,
) -> ConsumerLagClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagClaimService:
    """Moves consumer lag claims through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagClaimStore
    validator: ConsumerLagClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagClaimStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagClaimStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consumer_lag_claim_service(store: ConsumerLagClaimStore, clock: Clock) -> ConsumerLagClaimService:
    return ConsumerLagClaimService(
        store=store,
        validator=default_consumer_lag_claim_validator(),
        clock=clock,
        journal=[],
    )


def consumer_lag_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7431.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7431.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_consumer_lag_claim(score: float) -> str:
    """Names the band a consumer lag claim score falls in."""
    if score < 4.0:
        return "minimal"
    if score < 4.8:
        return "elevated"
    if score < 49.1:
        return "ok"
    if score < 97.3:
        return "watch"
    return "medium"
