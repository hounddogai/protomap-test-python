"""Tiered budget variances: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredBudgetVarianceStatus(StrEnum):
    """Where a tiered budget variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredBudgetVariance:
    """The record of a tiered budget variance and its current status."""

    code: str
    title: str
    retries: int
    owner_team: str
    locale: str
    starts_at: int
    description: str
    status: TieredBudgetVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBudgetVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredBudgetVarianceStatus) -> bool:
        match self.status:
            case TieredBudgetVarianceStatus.OPEN:
                match next_:
                    case TieredBudgetVarianceStatus.IN_REVIEW | TieredBudgetVarianceStatus.REOPENED:
                        return True
                return False
            case TieredBudgetVarianceStatus.IN_REVIEW:
                return next_ == TieredBudgetVarianceStatus.RESOLVED or next_ == TieredBudgetVarianceStatus.ARCHIVED
            case TieredBudgetVarianceStatus.RESOLVED:
                match next_:
                    case TieredBudgetVarianceStatus.REOPENED | TieredBudgetVarianceStatus.ARCHIVED:
                        return True
                return False
            case TieredBudgetVarianceStatus.REOPENED:
                match next_:
                    case TieredBudgetVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredBudgetVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered budget variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.retries) + float(self.starts_at), 2)

    def copy(self) -> TieredBudgetVariance:
        return TieredBudgetVariance(
            code=self.code,
            title=self.title,
            retries=self.retries,
            owner_team=self.owner_team,
            locale=self.locale,
            starts_at=self.starts_at,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_budget_variance(code: str, title: str) -> TieredBudgetVariance:
    """Starts a tiered budget variance in status open."""
    return TieredBudgetVariance(
        code=code,
        title=title,
        retries=0,
        owner_team="",
        locale="",
        starts_at=0,
        description="",
        status=TieredBudgetVarianceStatus.OPEN,
    )


class TieredBudgetVarianceRule(Protocol):
    """A rule a tiered budget variance must pass. Check returns its problems, or none."""

    def check(self, item: TieredBudgetVariance) -> list[str]: ...


@dataclass
class TieredBudgetVarianceRequiredLocaleRule:
    message: str

    def check(self, item: TieredBudgetVariance) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetVarianceCodeLengthRule:
    max_length: int

    def check(self, item: TieredBudgetVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetVarianceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredBudgetVariance) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetVarianceRequiredCodeRule:
    message: str

    def check(self, item: TieredBudgetVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetVarianceRequiredOwnerTeamRule:
    message: str

    def check(self, item: TieredBudgetVariance) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetVarianceValidator:
    """Runs every rule of a tiered budget variance."""

    rules: list[TieredBudgetVarianceRule]

    def validate(self, item: TieredBudgetVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredBudgetVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBudgetVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_budget_variance_validator() -> TieredBudgetVarianceValidator:
    return TieredBudgetVarianceValidator(
        rules=[TieredBudgetVarianceRequiredLocaleRule(message="tiered budget variance needs a value"), TieredBudgetVarianceCodeLengthRule(max_length=86400), TieredBudgetVarianceOwnerTeamLengthRule(max_length=1000), TieredBudgetVarianceRequiredCodeRule(message="tiered budget variance needs a value"), TieredBudgetVarianceRequiredOwnerTeamRule(message="tiered budget variance needs an entry")],
    )


class TieredBudgetVarianceStore(Protocol):
    """Keeps tiered budget variances by code."""

    def find(self, code: str) -> TieredBudgetVariance | None: ...

    def save(self, item: TieredBudgetVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBudgetVariance]: ...


@dataclass
class MemoryTieredBudgetVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBudgetVariance]
    order: list[str]

    def find(self, code: str) -> TieredBudgetVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBudgetVariance) -> None:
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

    def list(self) -> list[TieredBudgetVariance]:
        out: list[TieredBudgetVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_budget_variance_store() -> TieredBudgetVarianceStore:
    return MemoryTieredBudgetVarianceStore(items={}, order=[])


@dataclass
class CachedTieredBudgetVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBudgetVarianceStore
    entries: dict[str, TieredBudgetVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBudgetVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBudgetVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBudgetVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBudgetVariance]:
        return self.inner.list()


def new_cached_tiered_budget_variance_store(
    inner: MemoryTieredBudgetVarianceStore,
    ttl: int,
    clock: Clock,
) -> TieredBudgetVarianceStore:
    return CachedTieredBudgetVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBudgetVarianceQuery:
    """Selects tiered budget variances. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBudgetVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBudgetVariance]) -> list[TieredBudgetVariance]:
        matched: list[TieredBudgetVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_budget_variances(
    store: TieredBudgetVarianceStore,
    query: TieredBudgetVarianceQuery,
) -> list[TieredBudgetVariance]:
    return query.apply(store.list())


@dataclass
class TieredBudgetVarianceReport:
    """Totals of tiered budget variances by owner team."""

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


def build_tiered_budget_variance_report(
    title: str,
    items: list[TieredBudgetVariance],
    clock: Clock,
) -> TieredBudgetVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredBudgetVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredBudgetVarianceCoordinator:
    """Moves tiered budget variances through their life cycle and keeps a journal of what it did."""

    store: TieredBudgetVarianceStore
    validator: TieredBudgetVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered budget variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredBudgetVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered budget variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredBudgetVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_budget_variance_coordinator(
    store: TieredBudgetVarianceStore,
    clock: Clock,
) -> TieredBudgetVarianceCoordinator:
    return TieredBudgetVarianceCoordinator(
        store=store,
        validator=default_tiered_budget_variance_validator(),
        clock=clock,
        journal=[],
    )


def normalize_tiered_budget_variance_code(code: str) -> str:
    """Puts a tiered budget variance code in its canonical TBV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TBV-"):
        return clean
    return f"TBV-{clean.replace(' ', '-')}"


def tiered_budget_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def tiered_budget_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
