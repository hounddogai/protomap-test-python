"""Capped dead letter exceptions: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedDeadLetterExceptionStatus(StrEnum):
    """Where a capped dead letter exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedDeadLetterException:
    """A capped dead letter exception. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    updated_at: int
    sample_rate: float
    active: bool
    owner_team: str
    priority: int
    score: float
    timezone: str
    status: CappedDeadLetterExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeadLetterExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedDeadLetterExceptionStatus) -> bool:
        match self.status:
            case CappedDeadLetterExceptionStatus.OPEN:
                match next_:
                    case CappedDeadLetterExceptionStatus.RESOLVED:
                        return True
                return False
            case CappedDeadLetterExceptionStatus.IN_REVIEW:
                match next_:
                    case CappedDeadLetterExceptionStatus.REOPENED | CappedDeadLetterExceptionStatus.ARCHIVED:
                        return True
                return False
            case CappedDeadLetterExceptionStatus.RESOLVED:
                return next_ == CappedDeadLetterExceptionStatus.ARCHIVED
            case CappedDeadLetterExceptionStatus.REOPENED:
                return next_ == CappedDeadLetterExceptionStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedDeadLetterExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped dead letter exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.score * float(self.updated_at), 2)

    def copy(self) -> CappedDeadLetterException:
        return CappedDeadLetterException(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            active=self.active,
            owner_team=self.owner_team,
            priority=self.priority,
            score=self.score,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_dead_letter_exception(code: str, name: str) -> CappedDeadLetterException:
    """Starts a capped dead letter exception in status open."""
    return CappedDeadLetterException(
        code=code,
        name=name,
        checksum="",
        updated_at=0,
        sample_rate=0.0,
        active=False,
        owner_team="",
        priority=0,
        score=0.0,
        timezone="",
        status=CappedDeadLetterExceptionStatus.OPEN,
    )


class CappedDeadLetterExceptionRule(Protocol):
    """A rule a capped dead letter exception must pass. Check returns its problems, or none."""

    def check(self, item: CappedDeadLetterException) -> list[str]: ...


@dataclass
class CappedDeadLetterExceptionChecksumLengthRule:
    max_length: int

    def check(self, item: CappedDeadLetterException) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeadLetterExceptionRequiredCodeRule:
    message: str

    def check(self, item: CappedDeadLetterException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeadLetterExceptionAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: CappedDeadLetterException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class CappedDeadLetterExceptionNameLengthRule:
    max_length: int

    def check(self, item: CappedDeadLetterException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeadLetterExceptionCodeLengthRule:
    max_length: int

    def check(self, item: CappedDeadLetterException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeadLetterExceptionRequiredNameRule:
    message: str

    def check(self, item: CappedDeadLetterException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeadLetterExceptionValidator:
    """Runs every rule of a capped dead letter exception."""

    rules: list[CappedDeadLetterExceptionRule]

    def validate(self, item: CappedDeadLetterException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedDeadLetterException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDeadLetterException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_dead_letter_exception_validator() -> CappedDeadLetterExceptionValidator:
    return CappedDeadLetterExceptionValidator(
        rules=[CappedDeadLetterExceptionChecksumLengthRule(max_length=120), CappedDeadLetterExceptionRequiredCodeRule(message="capped dead letter exception needs an entry"), CappedDeadLetterExceptionAllowedChecksumRule(allowed=[]), CappedDeadLetterExceptionNameLengthRule(max_length=86400), CappedDeadLetterExceptionCodeLengthRule(max_length=64), CappedDeadLetterExceptionRequiredNameRule(message="capped dead letter exception needs this field")],
    )


class CappedDeadLetterExceptionStore(Protocol):
    """Keeps capped dead letter exceptions by code."""

    def find(self, code: str) -> CappedDeadLetterException | None: ...

    def save(self, item: CappedDeadLetterException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeadLetterException]: ...


@dataclass
class MemoryCappedDeadLetterExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeadLetterException]
    order: list[str]

    def find(self, code: str) -> CappedDeadLetterException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeadLetterException) -> None:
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

    def list(self) -> list[CappedDeadLetterException]:
        out: list[CappedDeadLetterException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_dead_letter_exception_store() -> CappedDeadLetterExceptionStore:
    return MemoryCappedDeadLetterExceptionStore(items={}, order=[])


@dataclass
class CachedCappedDeadLetterExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeadLetterExceptionStore
    entries: dict[str, CappedDeadLetterException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeadLetterException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeadLetterException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeadLetterException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeadLetterException]:
        return self.inner.list()


def new_cached_capped_dead_letter_exception_store(
    inner: MemoryCappedDeadLetterExceptionStore,
    ttl: int,
    clock: Clock,
) -> CappedDeadLetterExceptionStore:
    return CachedCappedDeadLetterExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeadLetterExceptionQuery:
    """Selects capped dead letter exceptions. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeadLetterException) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeadLetterException]) -> list[CappedDeadLetterException]:
        matched: list[CappedDeadLetterException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_dead_letter_exceptions(
    store: CappedDeadLetterExceptionStore,
    query: CappedDeadLetterExceptionQuery,
) -> list[CappedDeadLetterException]:
    return query.apply(store.list())


@dataclass
class CappedDeadLetterExceptionView:
    """How screens and exports show a capped dead letter exception."""

    code: str
    name_text: str
    checksum_text: str
    updated_at: str
    sample_rate: str
    active: str
    owner_team: str
    priority: str
    score: str
    timezone_text: str
    status_label: str


def to_capped_dead_letter_exception_view(item: CappedDeadLetterException) -> CappedDeadLetterExceptionView:
    return CappedDeadLetterExceptionView(
        code=item.code,
        name_text=item.name,
        checksum_text=truncate(item.checksum, 40),
        updated_at=str(item.updated_at),
        sample_rate=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        owner_team=truncate(item.owner_team, 80),
        priority=str(item.priority),
        score=format(item.score, ".2f"),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_capped_dead_letter_exception_views(
    items: list[CappedDeadLetterException],
) -> list[CappedDeadLetterExceptionView]:
    views: list[CappedDeadLetterExceptionView] = []
    for item in items:
        views.append(to_capped_dead_letter_exception_view(item))
    return views


def sum_capped_dead_letter_exception_view(view: CappedDeadLetterExceptionView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_priority = int(view.priority)
    return float(parsed_updated_at) + parsed_sample_rate + float(parsed_priority)


@dataclass
class CappedDeadLetterExceptionReport:
    """Totals of capped dead letter exceptions by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_capped_dead_letter_exception_report(
    title: str,
    items: list[CappedDeadLetterException],
    clock: Clock,
) -> CappedDeadLetterExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedDeadLetterExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedDeadLetterExceptionService:
    """Moves capped dead letter exceptions through their life cycle and keeps a journal of what it did."""

    store: CappedDeadLetterExceptionStore
    validator: CappedDeadLetterExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped dead letter exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedDeadLetterExceptionStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped dead letter exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedDeadLetterExceptionStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_capped_dead_letter_exception_service(
    store: CappedDeadLetterExceptionStore,
    clock: Clock,
) -> CappedDeadLetterExceptionService:
    return CappedDeadLetterExceptionService(
        store=store,
        validator=default_capped_dead_letter_exception_validator(),
        clock=clock,
        journal=[],
    )


def capped_dead_letter_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61110.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61110.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_dead_letter_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-dead-letter-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_dead_letter_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_capped_dead_letter_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
