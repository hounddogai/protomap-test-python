"""Strict parameter plans: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictParameterPlanStatus(StrEnum):
    """Where a strict parameter plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictParameterPlan:
    """A strict parameter plan. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    expires_at: int
    category: str
    unit: str
    discount: float
    archived: bool
    ceiling: float
    reviewer: str
    status: StrictParameterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictParameterPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictParameterPlanStatus) -> bool:
        match self.status:
            case StrictParameterPlanStatus.NEW:
                return next_ == StrictParameterPlanStatus.QUEUED or next_ == StrictParameterPlanStatus.RUNNING
            case StrictParameterPlanStatus.QUEUED:
                match next_:
                    case StrictParameterPlanStatus.FAILED:
                        return True
                return False
            case StrictParameterPlanStatus.RUNNING:
                match next_:
                    case StrictParameterPlanStatus.FAILED:
                        return True
                return False
            case StrictParameterPlanStatus.DONE:
                match next_:
                    case StrictParameterPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictParameterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict parameter plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(self.ceiling * float(self.capacity), 2)

    def copy(self) -> StrictParameterPlan:
        return StrictParameterPlan(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            expires_at=self.expires_at,
            category=self.category,
            unit=self.unit,
            discount=self.discount,
            archived=self.archived,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_parameter_plan(code: str, name: str) -> StrictParameterPlan:
    """Starts a strict parameter plan in status new."""
    return StrictParameterPlan(
        code=code,
        name=name,
        capacity=0,
        expires_at=0,
        category="",
        unit="",
        discount=0.0,
        archived=False,
        ceiling=0.0,
        reviewer="",
        status=StrictParameterPlanStatus.NEW,
    )


class StrictParameterPlanRule(Protocol):
    """A rule a strict parameter plan must pass. Check returns its problems, or none."""

    def check(self, item: StrictParameterPlan) -> list[str]: ...


@dataclass
class StrictParameterPlanCategoryLengthRule:
    max_length: int

    def check(self, item: StrictParameterPlan) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterPlanCodeLengthRule:
    max_length: int

    def check(self, item: StrictParameterPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterPlanRequiredCategoryRule:
    message: str

    def check(self, item: StrictParameterPlan) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterPlanRequiredCodeRule:
    message: str

    def check(self, item: StrictParameterPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterPlanRequiredNameRule:
    message: str

    def check(self, item: StrictParameterPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterPlanValidator:
    """Runs every rule of a strict parameter plan."""

    rules: list[StrictParameterPlanRule]

    def validate(self, item: StrictParameterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictParameterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictParameterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_parameter_plan_validator() -> StrictParameterPlanValidator:
    return StrictParameterPlanValidator(
        rules=[StrictParameterPlanCategoryLengthRule(max_length=64), StrictParameterPlanCodeLengthRule(max_length=1000), StrictParameterPlanRequiredCategoryRule(message="strict parameter plan needs this field"), StrictParameterPlanRequiredCodeRule(message="strict parameter plan needs a value"), StrictParameterPlanRequiredNameRule(message="strict parameter plan needs this field")],
    )


class StrictParameterPlanStore(Protocol):
    """Keeps strict parameter plans by code."""

    def find(self, code: str) -> StrictParameterPlan | None: ...

    def save(self, item: StrictParameterPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictParameterPlan]: ...


@dataclass
class MemoryStrictParameterPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictParameterPlan]
    order: list[str]

    def find(self, code: str) -> StrictParameterPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictParameterPlan) -> None:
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

    def list(self) -> list[StrictParameterPlan]:
        out: list[StrictParameterPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_parameter_plan_store() -> StrictParameterPlanStore:
    return MemoryStrictParameterPlanStore(items={}, order=[])


@dataclass
class CachedStrictParameterPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictParameterPlanStore
    entries: dict[str, StrictParameterPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictParameterPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictParameterPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictParameterPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictParameterPlan]:
        return self.inner.list()


def new_cached_strict_parameter_plan_store(
    inner: MemoryStrictParameterPlanStore,
    ttl: int,
    clock: Clock,
) -> StrictParameterPlanStore:
    return CachedStrictParameterPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictParameterPlanQuery:
    """Selects strict parameter plans. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictParameterPlan) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictParameterPlan]) -> list[StrictParameterPlan]:
        matched: list[StrictParameterPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_parameter_plans(
    store: StrictParameterPlanStore,
    query: StrictParameterPlanQuery,
) -> list[StrictParameterPlan]:
    return query.apply(store.list())


@dataclass
class StrictParameterPlanView:
    """How screens and exports show a strict parameter plan."""

    code: str
    name: str
    capacity_text: str
    expires_at: str
    category: str
    unit: str
    discount: str
    archived: str
    ceiling_text: str
    reviewer: str
    status_label: str


def to_strict_parameter_plan_view(item: StrictParameterPlan) -> StrictParameterPlanView:
    return StrictParameterPlanView(
        code=item.code,
        name=item.name,
        capacity_text=str(item.capacity),
        expires_at=str(item.expires_at),
        category=truncate(item.category, 80),
        unit=item.unit,
        discount=format(item.discount, ".2f"),
        archived=f"{item.archived}",
        ceiling_text=format(item.ceiling, ".2f"),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_strict_parameter_plan_views(items: list[StrictParameterPlan]) -> list[StrictParameterPlanView]:
    views: list[StrictParameterPlanView] = []
    for item in items:
        views.append(to_strict_parameter_plan_view(item))
    return views


def sum_strict_parameter_plan_view(view: StrictParameterPlanView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_expires_at = int(view.expires_at)
    parsed_discount = float(view.discount)
    return float(parsed_capacity) + float(parsed_expires_at) + parsed_discount


@dataclass
class StrictParameterPlanReport:
    """Totals of strict parameter plans by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_strict_parameter_plan_report(
    title: str,
    items: list[StrictParameterPlan],
    clock: Clock,
) -> StrictParameterPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictParameterPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictParameterPlanManager:
    """Moves strict parameter plans through their life cycle and keeps a journal of what it did."""

    store: StrictParameterPlanStore
    validator: StrictParameterPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictParameterPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictParameterPlanStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_parameter_plan_manager(store: StrictParameterPlanStore, clock: Clock) -> StrictParameterPlanManager:
    return StrictParameterPlanManager(
        store=store,
        validator=default_strict_parameter_plan_validator(),
        clock=clock,
        journal=[],
    )


def classify_strict_parameter_plan(score: float) -> str:
    """Names the band a strict parameter plan score falls in."""
    if score < 69.5:
        return "critical"
    if score < 78.2:
        return "elevated"
    if score < 84.7:
        return "ok"
    if score < 91.5:
        return "high"
    return "minimal"


def strict_parameter_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
