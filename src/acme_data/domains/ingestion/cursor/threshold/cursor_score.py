"""Cursor scores: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class CursorScoreStatus(StrEnum):
    """Where a cursor score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorScore:
    """A cursor score. Its code is unique within a tenant."""

    code: str
    name: str
    freshness_hours: int
    archived: bool
    sequence: int
    summary: str
    discount: float
    ends_at: int
    null_ratio: float
    status: CursorScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorScoreStatus) -> bool:
        match self.status:
            case CursorScoreStatus.CREATED:
                return next_ == CursorScoreStatus.PUBLISHED
            case CursorScoreStatus.VALIDATED:
                match next_:
                    case CursorScoreStatus.RETIRED:
                        return True
                return False
            case CursorScoreStatus.PUBLISHED:
                return next_ == CursorScoreStatus.RETIRED
        return False

    def move_to(self, next_: CursorScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.sequence) * float(self.freshness_hours), 2)

    def copy(self) -> CursorScore:
        return CursorScore(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            sequence=self.sequence,
            summary=self.summary,
            discount=self.discount,
            ends_at=self.ends_at,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_score(code: str, name: str) -> CursorScore:
    """Starts a cursor score in status created."""
    return CursorScore(
        code=code,
        name=name,
        freshness_hours=0,
        archived=False,
        sequence=0,
        summary="",
        discount=0.0,
        ends_at=0,
        null_ratio=0.0,
        status=CursorScoreStatus.CREATED,
    )


class CursorScoreRule(Protocol):
    """A rule a cursor score must pass. Check returns its problems, or none."""

    def check(self, item: CursorScore) -> list[str]: ...


@dataclass
class CursorScoreDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CursorScore) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class CursorScoreCodePrefixRule:
    prefix: str

    def check(self, item: CursorScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorScoreEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CursorScore) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class CursorScoreRequiredSummaryRule:
    message: str

    def check(self, item: CursorScore) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorScoreFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CursorScore) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorScoreValidator:
    """Runs every rule of a cursor score."""

    rules: list[CursorScoreRule]

    def validate(self, item: CursorScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_score_validator() -> CursorScoreValidator:
    return CursorScoreValidator(
        rules=[CursorScoreDiscountRangeRule(min=9.5, max=4398.2), CursorScoreCodePrefixRule(prefix="ACM"), CursorScoreEndsAtRangeRule(min=120, max=1000), CursorScoreRequiredSummaryRule(message="cursor score needs a value"), CursorScoreFreshnessHoursRangeRule(min=1000, max=3600)],
    )


class CursorScoreStore(Protocol):
    """Keeps cursor scores by code."""

    def find(self, code: str) -> CursorScore | None: ...

    def save(self, item: CursorScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorScore]: ...


@dataclass
class MemoryCursorScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorScore]
    order: list[str]

    def find(self, code: str) -> CursorScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorScore) -> None:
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

    def list(self) -> list[CursorScore]:
        out: list[CursorScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_score_store() -> CursorScoreStore:
    return MemoryCursorScoreStore(items={}, order=[])


@dataclass
class CachedCursorScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorScoreStore
    entries: dict[str, CursorScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorScore]:
        return self.inner.list()


def new_cached_cursor_score_store(inner: MemoryCursorScoreStore, ttl: int, clock: Clock) -> CursorScoreStore:
    return CachedCursorScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorScoreQuery:
    """Selects cursor scores. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorScore]) -> list[CursorScore]:
        matched: list[CursorScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_scores(store: CursorScoreStore, query: CursorScoreQuery) -> list[CursorScore]:
    return query.apply(store.list())


@dataclass
class CursorScoreManager:
    """Moves cursor scores through their life cycle and keeps a journal of what it did."""

    store: CursorScoreStore
    validator: CursorScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor score {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorScoreStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorScoreStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_cursor_score_manager(store: CursorScoreStore, clock: Clock) -> CursorScoreManager:
    return CursorScoreManager(store=store, validator=default_cursor_score_validator(), clock=clock, journal=[])


def cursor_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4234.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4234.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cursor_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
