"""Weighted budget mappings: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedBudgetMappingStatus(StrEnum):
    """Where a weighted budget mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedBudgetMapping:
    """The record of a weighted budget mapping and its current status."""

    code: str
    title: str
    score: float
    priority: int
    duration_minutes: int
    status: WeightedBudgetMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBudgetMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedBudgetMappingStatus) -> bool:
        match self.status:
            case WeightedBudgetMappingStatus.REQUESTED:
                return next_ == WeightedBudgetMappingStatus.REVOKED
            case WeightedBudgetMappingStatus.GRANTED:
                return next_ == WeightedBudgetMappingStatus.REVOKED or next_ == WeightedBudgetMappingStatus.EXPIRED
            case WeightedBudgetMappingStatus.REVOKED:
                match next_:
                    case WeightedBudgetMappingStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedBudgetMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted budget mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(float(self.priority) + self.score, 2)

    def copy(self) -> WeightedBudgetMapping:
        return WeightedBudgetMapping(
            code=self.code,
            title=self.title,
            score=self.score,
            priority=self.priority,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_budget_mapping(code: str, title: str) -> WeightedBudgetMapping:
    """Starts a weighted budget mapping in status requested."""
    return WeightedBudgetMapping(
        code=code,
        title=title,
        score=0.0,
        priority=0,
        duration_minutes=0,
        status=WeightedBudgetMappingStatus.REQUESTED,
    )


class WeightedBudgetMappingRule(Protocol):
    """A rule a weighted budget mapping must pass. Check returns its problems, or none."""

    def check(self, item: WeightedBudgetMapping) -> list[str]: ...


@dataclass
class WeightedBudgetMappingCodeLengthRule:
    max_length: int

    def check(self, item: WeightedBudgetMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBudgetMappingScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedBudgetMapping) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedBudgetMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedBudgetMapping) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedBudgetMappingAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedBudgetMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class WeightedBudgetMappingValidator:
    """Runs every rule of a weighted budget mapping."""

    rules: list[WeightedBudgetMappingRule]

    def validate(self, item: WeightedBudgetMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedBudgetMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedBudgetMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_budget_mapping_validator() -> WeightedBudgetMappingValidator:
    return WeightedBudgetMappingValidator(
        rules=[WeightedBudgetMappingCodeLengthRule(max_length=3600), WeightedBudgetMappingScoreRangeRule(min=0.5, max=4706.4), WeightedBudgetMappingPriorityRangeRule(min=64, max=80), WeightedBudgetMappingAllowedTitleRule(allowed=["seasonal", "global"])],
    )


class WeightedBudgetMappingStore(Protocol):
    """Keeps weighted budget mappings by code."""

    def find(self, code: str) -> WeightedBudgetMapping | None: ...

    def save(self, item: WeightedBudgetMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedBudgetMapping]: ...


@dataclass
class MemoryWeightedBudgetMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedBudgetMapping]
    order: list[str]

    def find(self, code: str) -> WeightedBudgetMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedBudgetMapping) -> None:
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

    def list(self) -> list[WeightedBudgetMapping]:
        out: list[WeightedBudgetMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_budget_mapping_store() -> WeightedBudgetMappingStore:
    return MemoryWeightedBudgetMappingStore(items={}, order=[])


@dataclass
class CachedWeightedBudgetMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedBudgetMappingStore
    entries: dict[str, WeightedBudgetMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedBudgetMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedBudgetMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedBudgetMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedBudgetMapping]:
        return self.inner.list()


def new_cached_weighted_budget_mapping_store(
    inner: MemoryWeightedBudgetMappingStore,
    ttl: int,
    clock: Clock,
) -> WeightedBudgetMappingStore:
    return CachedWeightedBudgetMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedBudgetMappingQuery:
    """Selects weighted budget mappings. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedBudgetMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedBudgetMapping]) -> list[WeightedBudgetMapping]:
        matched: list[WeightedBudgetMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_budget_mappings(
    store: WeightedBudgetMappingStore,
    query: WeightedBudgetMappingQuery,
) -> list[WeightedBudgetMapping]:
    return query.apply(store.list())


@dataclass
class WeightedBudgetMappingView:
    """How screens and exports show a weighted budget mapping."""

    code: str
    title: str
    score: str
    priority_text: str
    duration_minutes: str
    status_label: str


def to_weighted_budget_mapping_view(item: WeightedBudgetMapping) -> WeightedBudgetMappingView:
    return WeightedBudgetMappingView(
        code=item.code,
        title=item.title,
        score=format(item.score, ".2f"),
        priority_text=str(item.priority),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_budget_mapping_views(items: list[WeightedBudgetMapping]) -> list[WeightedBudgetMappingView]:
    views: list[WeightedBudgetMappingView] = []
    for item in items:
        views.append(to_weighted_budget_mapping_view(item))
    return views


def sum_weighted_budget_mapping_view(view: WeightedBudgetMappingView) -> float:
    parsed_score = float(view.score)
    parsed_priority = int(view.priority_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_score + float(parsed_priority) + float(parsed_duration_minutes)


def weighted_budget_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61782.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61782.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_budget_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
