"""Pending purpose checkpoints: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingPurposeCheckpointStatus(StrEnum):
    """Where a pending purpose checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingPurposeCheckpoint:
    """The record of a pending purpose checkpoint and its current status."""

    code: str
    title: str
    currency: str
    quantity: int
    rate: float
    maximum: float
    status: PendingPurposeCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPurposeCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingPurposeCheckpointStatus) -> bool:
        match self.status:
            case PendingPurposeCheckpointStatus.CREATED:
                match next_:
                    case PendingPurposeCheckpointStatus.PUBLISHED | PendingPurposeCheckpointStatus.RETIRED:
                        return True
                return False
            case PendingPurposeCheckpointStatus.VALIDATED:
                match next_:
                    case PendingPurposeCheckpointStatus.PUBLISHED:
                        return True
                return False
            case PendingPurposeCheckpointStatus.PUBLISHED:
                match next_:
                    case PendingPurposeCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingPurposeCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending purpose checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(float(self.quantity) + self.maximum, 2)

    def copy(self) -> PendingPurposeCheckpoint:
        return PendingPurposeCheckpoint(
            code=self.code,
            title=self.title,
            currency=self.currency,
            quantity=self.quantity,
            rate=self.rate,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_purpose_checkpoint(code: str, title: str) -> PendingPurposeCheckpoint:
    """Starts a pending purpose checkpoint in status created."""
    return PendingPurposeCheckpoint(
        code=code,
        title=title,
        currency="",
        quantity=0,
        rate=0.0,
        maximum=0.0,
        status=PendingPurposeCheckpointStatus.CREATED,
    )


class PendingPurposeCheckpointRule(Protocol):
    """A rule a pending purpose checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PendingPurposeCheckpoint) -> list[str]: ...


@dataclass
class PendingPurposeCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingPurposeCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class PendingPurposeCheckpointRequiredCurrencyRule:
    message: str

    def check(self, item: PendingPurposeCheckpoint) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPurposeCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: PendingPurposeCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPurposeCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: PendingPurposeCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingPurposeCheckpointValidator:
    """Runs every rule of a pending purpose checkpoint."""

    rules: list[PendingPurposeCheckpointRule]

    def validate(self, item: PendingPurposeCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingPurposeCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPurposeCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_purpose_checkpoint_validator() -> PendingPurposeCheckpointValidator:
    return PendingPurposeCheckpointValidator(
        rules=[PendingPurposeCheckpointAllowedCodeRule(allowed=["regional"]), PendingPurposeCheckpointRequiredCurrencyRule(message="pending purpose checkpoint needs a value"), PendingPurposeCheckpointTitleLengthRule(max_length=255), PendingPurposeCheckpointCodePrefixRule(prefix="ACM")],
    )


class PendingPurposeCheckpointStore(Protocol):
    """Keeps pending purpose checkpoints by code."""

    def find(self, code: str) -> PendingPurposeCheckpoint | None: ...

    def save(self, item: PendingPurposeCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPurposeCheckpoint]: ...


@dataclass
class MemoryPendingPurposeCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPurposeCheckpoint]
    order: list[str]

    def find(self, code: str) -> PendingPurposeCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPurposeCheckpoint) -> None:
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

    def list(self) -> list[PendingPurposeCheckpoint]:
        out: list[PendingPurposeCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_purpose_checkpoint_store() -> PendingPurposeCheckpointStore:
    return MemoryPendingPurposeCheckpointStore(items={}, order=[])


@dataclass
class CachedPendingPurposeCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPurposeCheckpointStore
    entries: dict[str, PendingPurposeCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPurposeCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPurposeCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPurposeCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPurposeCheckpoint]:
        return self.inner.list()


def new_cached_pending_purpose_checkpoint_store(
    inner: MemoryPendingPurposeCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PendingPurposeCheckpointStore:
    return CachedPendingPurposeCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPurposeCheckpointQuery:
    """Selects pending purpose checkpoints. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPurposeCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPurposeCheckpoint]) -> list[PendingPurposeCheckpoint]:
        matched: list[PendingPurposeCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_purpose_checkpoints(
    store: PendingPurposeCheckpointStore,
    query: PendingPurposeCheckpointQuery,
) -> list[PendingPurposeCheckpoint]:
    return query.apply(store.list())


@dataclass
class PendingPurposeCheckpointReport:
    """Totals of pending purpose checkpoints by title."""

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


def build_pending_purpose_checkpoint_report(
    title: str,
    items: list[PendingPurposeCheckpoint],
    clock: Clock,
) -> PendingPurposeCheckpointReport:
    groups: dict[str, list[PendingPurposeCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingPurposeCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PendingPurposeCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingPurposeCheckpointService:
    """Moves pending purpose checkpoints through their life cycle and keeps a journal of what it did."""

    store: PendingPurposeCheckpointStore
    validator: PendingPurposeCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending purpose checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingPurposeCheckpointStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending purpose checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingPurposeCheckpointStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_pending_purpose_checkpoint_service(
    store: PendingPurposeCheckpointStore,
    clock: Clock,
) -> PendingPurposeCheckpointService:
    return PendingPurposeCheckpointService(
        store=store,
        validator=default_pending_purpose_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_purpose_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-purpose-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_purpose_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def pending_purpose_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50680.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50680.0:
            break
        spent += amount
        accepted += 1
    return accepted
