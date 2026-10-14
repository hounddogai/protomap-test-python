"""Tiered rollback exceptions: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredRollbackExceptionStatus(StrEnum):
    """Where a tiered rollback exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredRollbackException:
    """A tiered rollback exception. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    retries: int
    archived: bool
    country: str
    locale: str
    status: TieredRollbackExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRollbackExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredRollbackExceptionStatus) -> bool:
        match self.status:
            case TieredRollbackExceptionStatus.IDLE:
                match next_:
                    case TieredRollbackExceptionStatus.STOPPED:
                        return True
                return False
            case TieredRollbackExceptionStatus.WARMING:
                return next_ == TieredRollbackExceptionStatus.READY or next_ == TieredRollbackExceptionStatus.DRAINING
            case TieredRollbackExceptionStatus.READY:
                match next_:
                    case TieredRollbackExceptionStatus.DRAINING:
                        return True
                return False
            case TieredRollbackExceptionStatus.DRAINING:
                return next_ == TieredRollbackExceptionStatus.STOPPED
        return False

    def move_to(self, next_: TieredRollbackExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rollback exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(self.rate * float(self.retries), 2)

    def copy(self) -> TieredRollbackException:
        return TieredRollbackException(
            code=self.code,
            label=self.label,
            rate=self.rate,
            retries=self.retries,
            archived=self.archived,
            country=self.country,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_rollback_exception(code: str, label: str) -> TieredRollbackException:
    """Starts a tiered rollback exception in status idle."""
    return TieredRollbackException(
        code=code,
        label=label,
        rate=0.0,
        retries=0,
        archived=False,
        country="",
        locale="",
        status=TieredRollbackExceptionStatus.IDLE,
    )


class TieredRollbackExceptionRule(Protocol):
    """A rule a tiered rollback exception must pass. Check returns its problems, or none."""

    def check(self, item: TieredRollbackException) -> list[str]: ...


@dataclass
class TieredRollbackExceptionAllowedCountryRule:
    allowed: list[str]

    def check(self, item: TieredRollbackException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is too long"]
        return []


@dataclass
class TieredRollbackExceptionArchivedGuardRule:
    limit: float

    def check(self, item: TieredRollbackException) -> list[str]:
        if item.archived and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredRollbackExceptionLabelLengthRule:
    max_length: int

    def check(self, item: TieredRollbackException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRollbackExceptionRequiredCountryRule:
    message: str

    def check(self, item: TieredRollbackException) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRollbackExceptionLocaleLengthRule:
    max_length: int

    def check(self, item: TieredRollbackException) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRollbackExceptionValidator:
    """Runs every rule of a tiered rollback exception."""

    rules: list[TieredRollbackExceptionRule]

    def validate(self, item: TieredRollbackException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredRollbackException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRollbackException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rollback_exception_validator() -> TieredRollbackExceptionValidator:
    return TieredRollbackExceptionValidator(
        rules=[TieredRollbackExceptionAllowedCountryRule(allowed=["rolling", "regional", "lenient"]), TieredRollbackExceptionArchivedGuardRule(limit=7.9), TieredRollbackExceptionLabelLengthRule(max_length=120), TieredRollbackExceptionRequiredCountryRule(message="tiered rollback exception needs a value"), TieredRollbackExceptionLocaleLengthRule(max_length=32)],
    )


class TieredRollbackExceptionStore(Protocol):
    """Keeps tiered rollback exceptions by code."""

    def find(self, code: str) -> TieredRollbackException | None: ...

    def save(self, item: TieredRollbackException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRollbackException]: ...


@dataclass
class MemoryTieredRollbackExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRollbackException]
    order: list[str]

    def find(self, code: str) -> TieredRollbackException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRollbackException) -> None:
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

    def list(self) -> list[TieredRollbackException]:
        out: list[TieredRollbackException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rollback_exception_store() -> TieredRollbackExceptionStore:
    return MemoryTieredRollbackExceptionStore(items={}, order=[])


@dataclass
class CachedTieredRollbackExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRollbackExceptionStore
    entries: dict[str, TieredRollbackException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRollbackException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRollbackException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRollbackException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRollbackException]:
        return self.inner.list()


def new_cached_tiered_rollback_exception_store(
    inner: MemoryTieredRollbackExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredRollbackExceptionStore:
    return CachedTieredRollbackExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRollbackExceptionQuery:
    """Selects tiered rollback exceptions. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRollbackException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRollbackException]) -> list[TieredRollbackException]:
        matched: list[TieredRollbackException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rollback_exceptions(
    store: TieredRollbackExceptionStore,
    query: TieredRollbackExceptionQuery,
) -> list[TieredRollbackException]:
    return query.apply(store.list())


@dataclass
class TieredRollbackExceptionReport:
    """Totals of tiered rollback exceptions by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_rollback_exception_report(
    title: str,
    items: list[TieredRollbackException],
    clock: Clock,
) -> TieredRollbackExceptionReport:
    groups: dict[str, list[TieredRollbackException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredRollbackException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return TieredRollbackExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredRollbackExceptionCoordinator:
    """Moves tiered rollback exceptions through their life cycle and keeps a journal of what it did."""

    store: TieredRollbackExceptionStore
    validator: TieredRollbackExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRollbackExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRollbackExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_tiered_rollback_exception_coordinator(
    store: TieredRollbackExceptionStore,
    clock: Clock,
) -> TieredRollbackExceptionCoordinator:
    return TieredRollbackExceptionCoordinator(
        store=store,
        validator=default_tiered_rollback_exception_validator(),
        clock=clock,
        journal=[],
    )


def probe_tiered_rollback_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-rollback-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_rollback_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_rollback_exception(score: float) -> str:
    """Names the band a tiered rollback exception score falls in."""
    if score < 14.3:
        return "watch"
    if score < 34.3:
        return "ok"
    if score < 37.5:
        return "critical"
    return "minimal"
