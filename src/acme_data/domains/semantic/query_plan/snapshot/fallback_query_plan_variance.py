"""Fallback query plan variances: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackQueryPlanVarianceStatus(StrEnum):
    """Where a fallback query plan variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackQueryPlanVariance:
    """One fallback query plan variance, with what the planners need to act on it."""

    code: str
    label: str
    notes: str
    summary: str
    owner_team: str
    budget: float
    starts_at: int
    limit: int
    revision: int
    ratio: float
    column: str
    status: FallbackQueryPlanVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryPlanVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryPlanVarianceStatus) -> bool:
        match self.status:
            case FallbackQueryPlanVarianceStatus.CREATED:
                match next_:
                    case FallbackQueryPlanVarianceStatus.PUBLISHED:
                        return True
                return False
            case FallbackQueryPlanVarianceStatus.VALIDATED:
                match next_:
                    case FallbackQueryPlanVarianceStatus.PUBLISHED:
                        return True
                return False
            case FallbackQueryPlanVarianceStatus.PUBLISHED:
                match next_:
                    case FallbackQueryPlanVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryPlanVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query plan variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.revision) + float(self.starts_at), 2)

    def copy(self) -> FallbackQueryPlanVariance:
        return FallbackQueryPlanVariance(
            code=self.code,
            label=self.label,
            notes=self.notes,
            summary=self.summary,
            owner_team=self.owner_team,
            budget=self.budget,
            starts_at=self.starts_at,
            limit=self.limit,
            revision=self.revision,
            ratio=self.ratio,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_query_plan_variance(code: str, label: str) -> FallbackQueryPlanVariance:
    """Starts a fallback query plan variance in status created."""
    return FallbackQueryPlanVariance(
        code=code,
        label=label,
        notes="",
        summary="",
        owner_team="",
        budget=0.0,
        starts_at=0,
        limit=0,
        revision=0,
        ratio=0.0,
        column="",
        status=FallbackQueryPlanVarianceStatus.CREATED,
    )


class FallbackQueryPlanVarianceRule(Protocol):
    """A rule a fallback query plan variance must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryPlanVariance) -> list[str]: ...


@dataclass
class FallbackQueryPlanVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackQueryPlanVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class FallbackQueryPlanVarianceRequiredLabelRule:
    message: str

    def check(self, item: FallbackQueryPlanVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryPlanVarianceStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackQueryPlanVariance) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class FallbackQueryPlanVarianceLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackQueryPlanVariance) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQueryPlanVarianceRequiredSummaryRule:
    message: str

    def check(self, item: FallbackQueryPlanVariance) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryPlanVarianceValidator:
    """Runs every rule of a fallback query plan variance."""

    rules: list[FallbackQueryPlanVarianceRule]

    def validate(self, item: FallbackQueryPlanVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackQueryPlanVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryPlanVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_plan_variance_validator() -> FallbackQueryPlanVarianceValidator:
    return FallbackQueryPlanVarianceValidator(
        rules=[FallbackQueryPlanVarianceAllowedCodeRule(allowed=["global", "primary", "seasonal"]), FallbackQueryPlanVarianceRequiredLabelRule(message="fallback query plan variance needs a value"), FallbackQueryPlanVarianceStartsAtRangeRule(min=32, max=86400), FallbackQueryPlanVarianceLimitRangeRule(min=32, max=86400), FallbackQueryPlanVarianceRequiredSummaryRule(message="fallback query plan variance needs an entry")],
    )


class FallbackQueryPlanVarianceStore(Protocol):
    """Keeps fallback query plan variances by code."""

    def find(self, code: str) -> FallbackQueryPlanVariance | None: ...

    def save(self, item: FallbackQueryPlanVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryPlanVariance]: ...


@dataclass
class MemoryFallbackQueryPlanVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryPlanVariance]
    order: list[str]

    def find(self, code: str) -> FallbackQueryPlanVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryPlanVariance) -> None:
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

    def list(self) -> list[FallbackQueryPlanVariance]:
        out: list[FallbackQueryPlanVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_plan_variance_store() -> FallbackQueryPlanVarianceStore:
    return MemoryFallbackQueryPlanVarianceStore(items={}, order=[])


@dataclass
class CachedFallbackQueryPlanVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryPlanVarianceStore
    entries: dict[str, FallbackQueryPlanVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryPlanVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryPlanVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryPlanVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryPlanVariance]:
        return self.inner.list()


def new_cached_fallback_query_plan_variance_store(
    inner: MemoryFallbackQueryPlanVarianceStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryPlanVarianceStore:
    return CachedFallbackQueryPlanVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryPlanVarianceQuery:
    """Selects fallback query plan variances. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryPlanVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryPlanVariance]) -> list[FallbackQueryPlanVariance]:
        matched: list[FallbackQueryPlanVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_plan_variances(
    store: FallbackQueryPlanVarianceStore,
    query: FallbackQueryPlanVarianceQuery,
) -> list[FallbackQueryPlanVariance]:
    return query.apply(store.list())


@dataclass
class FallbackQueryPlanVarianceView:
    """How screens and exports show a fallback query plan variance."""

    code_text: str
    label: str
    notes: str
    summary: str
    owner_team: str
    budget: str
    starts_at_text: str
    limit: str
    revision: str
    ratio_text: str
    column_text: str
    status_label: str


def to_fallback_query_plan_variance_view(item: FallbackQueryPlanVariance) -> FallbackQueryPlanVarianceView:
    return FallbackQueryPlanVarianceView(
        code_text=truncate(item.code, 80),
        label=item.label,
        notes=item.notes,
        summary=truncate(item.summary, 80),
        owner_team=item.owner_team,
        budget=format(item.budget, ".2f"),
        starts_at_text=str(item.starts_at),
        limit=str(item.limit),
        revision=str(item.revision),
        ratio_text=format(item.ratio, ".2f"),
        column_text=truncate(item.column, 40),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_query_plan_variance_views(
    items: list[FallbackQueryPlanVariance],
) -> list[FallbackQueryPlanVarianceView]:
    views: list[FallbackQueryPlanVarianceView] = []
    for item in items:
        views.append(to_fallback_query_plan_variance_view(item))
    return views


def sum_fallback_query_plan_variance_view(view: FallbackQueryPlanVarianceView) -> float:
    parsed_budget = float(view.budget)
    parsed_starts_at = int(view.starts_at_text)
    parsed_limit = int(view.limit)
    return parsed_budget + float(parsed_starts_at) + float(parsed_limit)


@dataclass
class FallbackQueryPlanVarianceDesk:
    """Moves fallback query plan variances through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryPlanVarianceStore
    validator: FallbackQueryPlanVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query plan variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryPlanVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query plan variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryPlanVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_fallback_query_plan_variance_desk(
    store: FallbackQueryPlanVarianceStore,
    clock: Clock,
) -> FallbackQueryPlanVarianceDesk:
    return FallbackQueryPlanVarianceDesk(
        store=store,
        validator=default_fallback_query_plan_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_query_plan_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_query_plan_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
