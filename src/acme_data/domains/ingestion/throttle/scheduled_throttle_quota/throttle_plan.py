"""Throttle plans: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ThrottlePlanStatus(StrEnum):
    """Where a throttle plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottlePlan:
    """One throttle plan, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    column: str
    minimum: float
    status: ThrottlePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottlePlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottlePlanStatus) -> bool:
        match self.status:
            case ThrottlePlanStatus.OPEN:
                match next_:
                    case ThrottlePlanStatus.ARCHIVED:
                        return True
                return False
            case ThrottlePlanStatus.IN_REVIEW:
                match next_:
                    case ThrottlePlanStatus.ARCHIVED:
                        return True
                return False
            case ThrottlePlanStatus.RESOLVED:
                return next_ == ThrottlePlanStatus.ARCHIVED
            case ThrottlePlanStatus.REOPENED:
                match next_:
                    case ThrottlePlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottlePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(self.minimum + self.cost, 2)

    def copy(self) -> ThrottlePlan:
        return ThrottlePlan(
            code=self.code,
            title=self.title,
            cost=self.cost,
            column=self.column,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_throttle_plan(code: str, title: str) -> ThrottlePlan:
    """Starts a throttle plan in status open."""
    return ThrottlePlan(code=code, title=title, cost=0.0, column="", minimum=0.0, status=ThrottlePlanStatus.OPEN)


class ThrottlePlanRule(Protocol):
    """A rule a throttle plan must pass. Check returns its problems, or none."""

    def check(self, item: ThrottlePlan) -> list[str]: ...


@dataclass
class ThrottlePlanAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ThrottlePlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is above maximum"]
        return []


@dataclass
class ThrottlePlanColumnLengthRule:
    max_length: int

    def check(self, item: ThrottlePlan) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottlePlanCodePrefixRule:
    prefix: str

    def check(self, item: ThrottlePlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottlePlanRequiredCodeRule:
    message: str

    def check(self, item: ThrottlePlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottlePlanRequiredColumnRule:
    message: str

    def check(self, item: ThrottlePlan) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottlePlanValidator:
    """Runs every rule of a throttle plan."""

    rules: list[ThrottlePlanRule]

    def validate(self, item: ThrottlePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottlePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottlePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_plan_validator() -> ThrottlePlanValidator:
    return ThrottlePlanValidator(
        rules=[ThrottlePlanAllowedColumnRule(allowed=["regional", "rolling", "manual"]), ThrottlePlanColumnLengthRule(max_length=1000), ThrottlePlanCodePrefixRule(prefix="ACM"), ThrottlePlanRequiredCodeRule(message="throttle plan needs this field"), ThrottlePlanRequiredColumnRule(message="throttle plan needs this field")],
    )


class ThrottlePlanStore(Protocol):
    """Keeps throttle plans by code."""

    def find(self, code: str) -> ThrottlePlan | None: ...

    def save(self, item: ThrottlePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottlePlan]: ...


@dataclass
class MemoryThrottlePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottlePlan]
    order: list[str]

    def find(self, code: str) -> ThrottlePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottlePlan) -> None:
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

    def list(self) -> list[ThrottlePlan]:
        out: list[ThrottlePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_plan_store() -> ThrottlePlanStore:
    return MemoryThrottlePlanStore(items={}, order=[])


@dataclass
class CachedThrottlePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottlePlanStore
    entries: dict[str, ThrottlePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottlePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottlePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottlePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottlePlan]:
        return self.inner.list()


def new_cached_throttle_plan_store(inner: MemoryThrottlePlanStore, ttl: int, clock: Clock) -> ThrottlePlanStore:
    return CachedThrottlePlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottlePlanQuery:
    """Selects throttle plans. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottlePlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottlePlan]) -> list[ThrottlePlan]:
        matched: list[ThrottlePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_plans(store: ThrottlePlanStore, query: ThrottlePlanQuery) -> list[ThrottlePlan]:
    return query.apply(store.list())


@dataclass
class ThrottlePlanView:
    """How screens and exports show a throttle plan."""

    code_text: str
    title_text: str
    cost_text: str
    column: str
    minimum: str
    status_label: str


def to_throttle_plan_view(item: ThrottlePlan) -> ThrottlePlanView:
    return ThrottlePlanView(
        code_text=item.code,
        title_text=item.title,
        cost_text=format(item.cost, ".2f"),
        column=truncate(item.column, 120),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_plan_views(items: list[ThrottlePlan]) -> list[ThrottlePlanView]:
    views: list[ThrottlePlanView] = []
    for item in items:
        views.append(to_throttle_plan_view(item))
    return views


def sum_throttle_plan_view(view: ThrottlePlanView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_minimum = float(view.minimum)
    return parsed_cost + parsed_minimum


@dataclass
class ThrottlePlanWorkflow:
    """Moves throttle plans through their life cycle and keeps a journal of what it did."""

    store: ThrottlePlanStore
    validator: ThrottlePlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottlePlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottlePlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_throttle_plan_workflow(store: ThrottlePlanStore, clock: Clock) -> ThrottlePlanWorkflow:
    return ThrottlePlanWorkflow(store=store, validator=default_throttle_plan_validator(), clock=clock, journal=[])


def classify_throttle_plan(score: float) -> str:
    """Names the band a throttle plan score falls in."""
    if score < 13.2:
        return "high"
    if score < 35.1:
        return "watch"
    if score < 57.0:
        return "medium"
    if score < 81.4:
        return "ok"
    return "elevated"


def throttle_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
