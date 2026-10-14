"""Global query cost targets: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlobalQueryCostTargetStatus(StrEnum):
    """Where a global query cost target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalQueryCostTarget:
    """The record of a global query cost target and its current status."""

    code: str
    label: str
    window_days: int
    category: str
    ceiling: float
    starts_at: int
    visible: bool
    description: str
    amount: float
    margin: float
    status: GlobalQueryCostTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryCostTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryCostTargetStatus) -> bool:
        match self.status:
            case GlobalQueryCostTargetStatus.PROPOSED:
                return next_ == GlobalQueryCostTargetStatus.WITHDRAWN
            case GlobalQueryCostTargetStatus.APPROVED:
                return next_ == GlobalQueryCostTargetStatus.REJECTED
            case GlobalQueryCostTargetStatus.REJECTED:
                return next_ == GlobalQueryCostTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalQueryCostTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query cost target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(self.margin * self.ceiling, 2)

    def copy(self) -> GlobalQueryCostTarget:
        return GlobalQueryCostTarget(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            category=self.category,
            ceiling=self.ceiling,
            starts_at=self.starts_at,
            visible=self.visible,
            description=self.description,
            amount=self.amount,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_query_cost_target(code: str, label: str) -> GlobalQueryCostTarget:
    """Starts a global query cost target in status proposed."""
    return GlobalQueryCostTarget(
        code=code,
        label=label,
        window_days=0,
        category="",
        ceiling=0.0,
        starts_at=0,
        visible=False,
        description="",
        amount=0.0,
        margin=0.0,
        status=GlobalQueryCostTargetStatus.PROPOSED,
    )


class GlobalQueryCostTargetRule(Protocol):
    """A rule a global query cost target must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryCostTarget) -> list[str]: ...


@dataclass
class GlobalQueryCostTargetLabelLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostTargetCategoryLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostTarget) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostTargetAmountRangeRule:
    min: float
    max: float

    def check(self, item: GlobalQueryCostTarget) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class GlobalQueryCostTargetAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: GlobalQueryCostTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is expired"]
        return []


@dataclass
class GlobalQueryCostTargetValidator:
    """Runs every rule of a global query cost target."""

    rules: list[GlobalQueryCostTargetRule]

    def validate(self, item: GlobalQueryCostTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalQueryCostTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryCostTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_cost_target_validator() -> GlobalQueryCostTargetValidator:
    return GlobalQueryCostTargetValidator(
        rules=[GlobalQueryCostTargetLabelLengthRule(max_length=80), GlobalQueryCostTargetCategoryLengthRule(max_length=32), GlobalQueryCostTargetAmountRangeRule(min=2.7, max=1224.0), GlobalQueryCostTargetAllowedDescriptionRule(allowed=["seasonal"])],
    )


class GlobalQueryCostTargetStore(Protocol):
    """Keeps global query cost targets by code."""

    def find(self, code: str) -> GlobalQueryCostTarget | None: ...

    def save(self, item: GlobalQueryCostTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryCostTarget]: ...


@dataclass
class MemoryGlobalQueryCostTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryCostTarget]
    order: list[str]

    def find(self, code: str) -> GlobalQueryCostTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryCostTarget) -> None:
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

    def list(self) -> list[GlobalQueryCostTarget]:
        out: list[GlobalQueryCostTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_cost_target_store() -> GlobalQueryCostTargetStore:
    return MemoryGlobalQueryCostTargetStore(items={}, order=[])


@dataclass
class CachedGlobalQueryCostTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryCostTargetStore
    entries: dict[str, GlobalQueryCostTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryCostTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryCostTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryCostTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryCostTarget]:
        return self.inner.list()


def new_cached_global_query_cost_target_store(
    inner: MemoryGlobalQueryCostTargetStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryCostTargetStore:
    return CachedGlobalQueryCostTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryCostTargetQuery:
    """Selects global query cost targets. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryCostTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryCostTarget]) -> list[GlobalQueryCostTarget]:
        matched: list[GlobalQueryCostTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_cost_targets(
    store: GlobalQueryCostTargetStore,
    query: GlobalQueryCostTargetQuery,
) -> list[GlobalQueryCostTarget]:
    return query.apply(store.list())


class GlobalQueryCostTargetAdjuster(Protocol):
    """One step of the global query cost target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryCostTarget, value: float) -> float: ...


@dataclass
class GlobalQueryCostTargetStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: GlobalQueryCostTarget, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapGlobalQueryCostTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQueryCostTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalQueryCostTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalQueryCostTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalQueryCostTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalQueryCostTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalQueryCostTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalQueryCostTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalQueryCostTargetEngine:
    """Runs the global query cost target steps in order and keeps a trace of each."""

    steps: list[GlobalQueryCostTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalQueryCostTarget) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[GlobalQueryCostTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_query_cost_target_engine(flags: Registry) -> GlobalQueryCostTargetEngine:
    return GlobalQueryCostTargetEngine(
        steps=[GlobalQueryCostTargetStartsAtOffsetAdjuster(weight=0.7), CapGlobalQueryCostTargetAdjuster(cap=2064.0), FlaggedGlobalQueryCostTargetAdjuster(flags=flags, flag="global-query-cost-target-default", percent=6.9), RoundingGlobalQueryCostTargetAdjuster(step=0.1), MinimumGlobalQueryCostTargetAdjuster(minimum=40.7)],
        trace=[],
        floor=4.9,
        ceiling=43324.9,
    )


@dataclass
class GlobalQueryCostTargetView:
    """How screens and exports show a global query cost target."""

    code: str
    label: str
    window_days_text: str
    category: str
    ceiling: str
    starts_at_text: str
    visible: str
    description: str
    amount: str
    margin: str
    status_label: str


def to_global_query_cost_target_view(item: GlobalQueryCostTarget) -> GlobalQueryCostTargetView:
    return GlobalQueryCostTargetView(
        code=truncate(item.code, 64),
        label=item.label,
        window_days_text=str(item.window_days),
        category=item.category,
        ceiling=format(item.ceiling, ".2f"),
        starts_at_text=str(item.starts_at),
        visible=f"{item.visible}",
        description=truncate(item.description, 64),
        amount=format(item.amount, ".2f"),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_query_cost_target_views(items: list[GlobalQueryCostTarget]) -> list[GlobalQueryCostTargetView]:
    views: list[GlobalQueryCostTargetView] = []
    for item in items:
        views.append(to_global_query_cost_target_view(item))
    return views


def sum_global_query_cost_target_view(view: GlobalQueryCostTargetView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_ceiling = float(view.ceiling)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_window_days) + parsed_ceiling + float(parsed_starts_at)


def global_query_cost_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3846.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3846.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_global_query_cost_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_query_cost_target_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
