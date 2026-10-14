"""Pending expectation scores: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingExpectationScoreStatus(StrEnum):
    """Where a pending expectation score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingExpectationScore:
    """One pending expectation score, with what the planners need to act on it."""

    code: str
    label: str
    currency: str
    owner_team: str
    created_at: int
    partition: str
    approved: bool
    minimum: float
    pinned: bool
    starts_at: int
    status: PendingExpectationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExpectationScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingExpectationScoreStatus) -> bool:
        match self.status:
            case PendingExpectationScoreStatus.OPEN:
                return next_ == PendingExpectationScoreStatus.RESOLVED or next_ == PendingExpectationScoreStatus.REOPENED
            case PendingExpectationScoreStatus.IN_REVIEW:
                match next_:
                    case PendingExpectationScoreStatus.REOPENED | PendingExpectationScoreStatus.ARCHIVED:
                        return True
                return False
            case PendingExpectationScoreStatus.RESOLVED:
                match next_:
                    case PendingExpectationScoreStatus.REOPENED | PendingExpectationScoreStatus.ARCHIVED:
                        return True
                return False
            case PendingExpectationScoreStatus.REOPENED:
                return next_ == PendingExpectationScoreStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingExpectationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending expectation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.created_at) - float(self.starts_at), 2)

    def copy(self) -> PendingExpectationScore:
        return PendingExpectationScore(
            code=self.code,
            label=self.label,
            currency=self.currency,
            owner_team=self.owner_team,
            created_at=self.created_at,
            partition=self.partition,
            approved=self.approved,
            minimum=self.minimum,
            pinned=self.pinned,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_expectation_score(code: str, label: str) -> PendingExpectationScore:
    """Starts a pending expectation score in status open."""
    return PendingExpectationScore(
        code=code,
        label=label,
        currency="",
        owner_team="",
        created_at=0,
        partition="",
        approved=False,
        minimum=0.0,
        pinned=False,
        starts_at=0,
        status=PendingExpectationScoreStatus.OPEN,
    )


class PendingExpectationScoreRule(Protocol):
    """A rule a pending expectation score must pass. Check returns its problems, or none."""

    def check(self, item: PendingExpectationScore) -> list[str]: ...


@dataclass
class PendingExpectationScoreCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingExpectationScore) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PendingExpectationScoreMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PendingExpectationScore) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class PendingExpectationScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingExpectationScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class PendingExpectationScoreCodeLengthRule:
    max_length: int

    def check(self, item: PendingExpectationScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingExpectationScoreValidator:
    """Runs every rule of a pending expectation score."""

    rules: list[PendingExpectationScoreRule]

    def validate(self, item: PendingExpectationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingExpectationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExpectationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_expectation_score_validator() -> PendingExpectationScoreValidator:
    return PendingExpectationScoreValidator(
        rules=[PendingExpectationScoreCreatedAtRangeRule(min=32, max=64), PendingExpectationScoreMinimumRangeRule(min=6.5, max=4330.6), PendingExpectationScoreAllowedCodeRule(allowed=[]), PendingExpectationScoreCodeLengthRule(max_length=32)],
    )


class PendingExpectationScoreStore(Protocol):
    """Keeps pending expectation scores by code."""

    def find(self, code: str) -> PendingExpectationScore | None: ...

    def save(self, item: PendingExpectationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExpectationScore]: ...


@dataclass
class MemoryPendingExpectationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExpectationScore]
    order: list[str]

    def find(self, code: str) -> PendingExpectationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExpectationScore) -> None:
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

    def list(self) -> list[PendingExpectationScore]:
        out: list[PendingExpectationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_expectation_score_store() -> PendingExpectationScoreStore:
    return MemoryPendingExpectationScoreStore(items={}, order=[])


@dataclass
class CachedPendingExpectationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExpectationScoreStore
    entries: dict[str, PendingExpectationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExpectationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExpectationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExpectationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExpectationScore]:
        return self.inner.list()


def new_cached_pending_expectation_score_store(
    inner: MemoryPendingExpectationScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingExpectationScoreStore:
    return CachedPendingExpectationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExpectationScoreQuery:
    """Selects pending expectation scores. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExpectationScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExpectationScore]) -> list[PendingExpectationScore]:
        matched: list[PendingExpectationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_expectation_scores(
    store: PendingExpectationScoreStore,
    query: PendingExpectationScoreQuery,
) -> list[PendingExpectationScore]:
    return query.apply(store.list())


@dataclass
class PendingExpectationScoreView:
    """How screens and exports show a pending expectation score."""

    code_text: str
    label_text: str
    currency: str
    owner_team: str
    created_at: str
    partition_text: str
    approved_text: str
    minimum_text: str
    pinned: str
    starts_at: str
    status_label: str


def to_pending_expectation_score_view(item: PendingExpectationScore) -> PendingExpectationScoreView:
    return PendingExpectationScoreView(
        code_text=item.code,
        label_text=item.label,
        currency=item.currency,
        owner_team=truncate(item.owner_team, 120),
        created_at=str(item.created_at),
        partition_text=truncate(item.partition, 64),
        approved_text=f"{item.approved}",
        minimum_text=format(item.minimum, ".2f"),
        pinned=f"{item.pinned}",
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_expectation_score_views(items: list[PendingExpectationScore]) -> list[PendingExpectationScoreView]:
    views: list[PendingExpectationScoreView] = []
    for item in items:
        views.append(to_pending_expectation_score_view(item))
    return views


def sum_pending_expectation_score_view(view: PendingExpectationScoreView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_minimum = float(view.minimum_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_created_at) + parsed_minimum + float(parsed_starts_at)


@dataclass
class PendingExpectationScoreReport:
    """Totals of pending expectation scores by owner team."""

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


def build_pending_expectation_score_report(
    title: str,
    items: list[PendingExpectationScore],
    clock: Clock,
) -> PendingExpectationScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingExpectationScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingExpectationScoreDesk:
    """Moves pending expectation scores through their life cycle and keeps a journal of what it did."""

    store: PendingExpectationScoreStore
    validator: PendingExpectationScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending expectation score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingExpectationScoreStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending expectation score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingExpectationScoreStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_expectation_score_desk(
    store: PendingExpectationScoreStore,
    clock: Clock,
) -> PendingExpectationScoreDesk:
    return PendingExpectationScoreDesk(
        store=store,
        validator=default_pending_expectation_score_validator(),
        clock=clock,
        journal=[],
    )


def classify_pending_expectation_score(score: float) -> str:
    """Names the band a pending expectation score score falls in."""
    if score < 27.9:
        return "elevated"
    if score < 45.1:
        return "low"
    if score < 76.4:
        return "high"
    return "watch"


def pending_expectation_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49377.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49377.0:
            break
        spent += amount
        accepted += 1
    return accepted
