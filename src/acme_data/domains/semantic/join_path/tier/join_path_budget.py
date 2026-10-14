"""Join path budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class JoinPathBudgetStatus(StrEnum):
    """Where a join path budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathBudget:
    """A join path budget. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    reviewer: str
    expires_at: int
    schema_version: int
    quantity: int
    country: str
    locale: str
    partition: str
    status: JoinPathBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathBudgetStatus) -> bool:
        match self.status:
            case JoinPathBudgetStatus.PLANNED:
                match next_:
                    case JoinPathBudgetStatus.SCHEDULED | JoinPathBudgetStatus.COMPLETED:
                        return True
                return False
            case JoinPathBudgetStatus.SCHEDULED:
                match next_:
                    case JoinPathBudgetStatus.IN_PROGRESS | JoinPathBudgetStatus.COMPLETED:
                        return True
                return False
            case JoinPathBudgetStatus.IN_PROGRESS:
                return next_ == JoinPathBudgetStatus.COMPLETED or next_ == JoinPathBudgetStatus.CANCELLED
            case JoinPathBudgetStatus.COMPLETED:
                match next_:
                    case JoinPathBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.expires_at) * float(self.schema_version), 2)

    def copy(self) -> JoinPathBudget:
        return JoinPathBudget(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            quantity=self.quantity,
            country=self.country,
            locale=self.locale,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_join_path_budget(code: str, name: str) -> JoinPathBudget:
    """Starts a join path budget in status planned."""
    return JoinPathBudget(
        code=code,
        name=name,
        ends_at=0,
        reviewer="",
        expires_at=0,
        schema_version=0,
        quantity=0,
        country="",
        locale="",
        partition="",
        status=JoinPathBudgetStatus.PLANNED,
    )


class JoinPathBudgetRule(Protocol):
    """A rule a join path budget must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathBudget) -> list[str]: ...


@dataclass
class JoinPathBudgetNameLengthRule:
    max_length: int

    def check(self, item: JoinPathBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathBudgetRequiredCodeRule:
    message: str

    def check(self, item: JoinPathBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathBudgetRequiredReviewerRule:
    message: str

    def check(self, item: JoinPathBudget) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathBudgetSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathBudget) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathBudgetCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathBudgetReviewerLengthRule:
    max_length: int

    def check(self, item: JoinPathBudget) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathBudgetValidator:
    """Runs every rule of a join path budget."""

    rules: list[JoinPathBudgetRule]

    def validate(self, item: JoinPathBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_budget_validator() -> JoinPathBudgetValidator:
    return JoinPathBudgetValidator(
        rules=[JoinPathBudgetNameLengthRule(max_length=255), JoinPathBudgetRequiredCodeRule(message="join path budget needs a value"), JoinPathBudgetRequiredReviewerRule(message="join path budget needs an entry"), JoinPathBudgetSchemaVersionRangeRule(min=64, max=255), JoinPathBudgetCodeLengthRule(max_length=255), JoinPathBudgetReviewerLengthRule(max_length=1000)],
    )


class JoinPathBudgetStore(Protocol):
    """Keeps join path budgets by code."""

    def find(self, code: str) -> JoinPathBudget | None: ...

    def save(self, item: JoinPathBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathBudget]: ...


@dataclass
class MemoryJoinPathBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathBudget]
    order: list[str]

    def find(self, code: str) -> JoinPathBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathBudget) -> None:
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

    def list(self) -> list[JoinPathBudget]:
        out: list[JoinPathBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_budget_store() -> JoinPathBudgetStore:
    return MemoryJoinPathBudgetStore(items={}, order=[])


@dataclass
class CachedJoinPathBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathBudgetStore
    entries: dict[str, JoinPathBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathBudget]:
        return self.inner.list()


def new_cached_join_path_budget_store(
    inner: MemoryJoinPathBudgetStore,
    ttl: int,
    clock: Clock,
) -> JoinPathBudgetStore:
    return CachedJoinPathBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathBudgetQuery:
    """Selects join path budgets. Empty fields match all."""

    country: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathBudget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathBudget]) -> list[JoinPathBudget]:
        matched: list[JoinPathBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_budgets(store: JoinPathBudgetStore, query: JoinPathBudgetQuery) -> list[JoinPathBudget]:
    return query.apply(store.list())


class JoinPathBudgetModifier(Protocol):
    """One step of the join path budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathBudget, value: float) -> float: ...


@dataclass
class FlaggedJoinPathBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathBudgetQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: JoinPathBudget, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingJoinPathBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapJoinPathBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumJoinPathBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class JoinPathBudgetEngine:
    """Runs the join path budget steps in order and keeps a trace of each."""

    steps: list[JoinPathBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathBudget) -> float:
        current = item.projected_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_budget_engine(flags: Registry) -> JoinPathBudgetEngine:
    return JoinPathBudgetEngine(
        steps=[FlaggedJoinPathBudgetAdjuster(flags=flags, flag="join-path-budget-primary", percent=-5.3), JoinPathBudgetQuantityOffsetAdjuster(weight=0.38), RoundingJoinPathBudgetAdjuster(step=0.05), CapJoinPathBudgetAdjuster(cap=36609.0), MinimumJoinPathBudgetAdjuster(minimum=48.6)],
        trace=[],
        floor=3.6,
        ceiling=17025.1,
    )


@dataclass
class JoinPathBudgetView:
    """How screens and exports show a join path budget."""

    code: str
    name: str
    ends_at_text: str
    reviewer: str
    expires_at: str
    schema_version: str
    quantity: str
    country: str
    locale: str
    partition: str
    status_label: str


def to_join_path_budget_view(item: JoinPathBudget) -> JoinPathBudgetView:
    return JoinPathBudgetView(
        code=item.code,
        name=truncate(item.name, 64),
        ends_at_text=str(item.ends_at),
        reviewer=item.reviewer,
        expires_at=str(item.expires_at),
        schema_version=str(item.schema_version),
        quantity=str(item.quantity),
        country=item.country,
        locale=item.locale,
        partition=truncate(item.partition, 64),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_budget_views(items: list[JoinPathBudget]) -> list[JoinPathBudgetView]:
    views: list[JoinPathBudgetView] = []
    for item in items:
        views.append(to_join_path_budget_view(item))
    return views


def sum_join_path_budget_view(view: JoinPathBudgetView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_expires_at = int(view.expires_at)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_ends_at) + float(parsed_expires_at) + float(parsed_schema_version)


@dataclass
class JoinPathBudgetReport:
    """Totals of join path budgets by country."""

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


def build_join_path_budget_report(title: str, items: list[JoinPathBudget], clock: Clock) -> JoinPathBudgetReport:
    groups: dict[str, list[JoinPathBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[JoinPathBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return JoinPathBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class JoinPathBudgetCoordinator:
    """Moves join path budgets through their life cycle and keeps a journal of what it did."""

    store: JoinPathBudgetStore
    validator: JoinPathBudgetValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathBudgetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathBudgetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_join_path_budget_coordinator(
    store: JoinPathBudgetStore,
    clock: Clock,
    flags: Registry,
) -> JoinPathBudgetCoordinator:
    return JoinPathBudgetCoordinator(
        store=store,
        validator=default_join_path_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_budget_engine(flags),
    )


def classify_join_path_budget(score: float) -> str:
    """Names the band a join path budget score falls in."""
    if score < 25.0:
        return "elevated"
    if score < 28.6:
        return "high"
    if score < 96.9:
        return "critical"
    return "low"


def join_path_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
