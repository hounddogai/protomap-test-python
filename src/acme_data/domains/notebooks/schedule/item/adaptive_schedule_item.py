"""Adaptive schedule items: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveScheduleItemStatus(StrEnum):
    """Where a adaptive schedule item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveScheduleItem:
    """A adaptive schedule item. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    cost: float
    score: float
    floor_value: float
    amount: float
    name: str
    status: AdaptiveScheduleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveScheduleItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveScheduleItemStatus) -> bool:
        match self.status:
            case AdaptiveScheduleItemStatus.PROPOSED:
                return next_ == AdaptiveScheduleItemStatus.APPROVED
            case AdaptiveScheduleItemStatus.APPROVED:
                return next_ == AdaptiveScheduleItemStatus.REJECTED or next_ == AdaptiveScheduleItemStatus.WITHDRAWN
            case AdaptiveScheduleItemStatus.REJECTED:
                match next_:
                    case AdaptiveScheduleItemStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveScheduleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schedule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(self.amount - self.floor_value, 2)

    def copy(self) -> AdaptiveScheduleItem:
        return AdaptiveScheduleItem(
            code=self.code,
            label=self.label,
            notes=self.notes,
            cost=self.cost,
            score=self.score,
            floor_value=self.floor_value,
            amount=self.amount,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_schedule_item(code: str, label: str) -> AdaptiveScheduleItem:
    """Starts a adaptive schedule item in status proposed."""
    return AdaptiveScheduleItem(
        code=code,
        label=label,
        notes="",
        cost=0.0,
        score=0.0,
        floor_value=0.0,
        amount=0.0,
        name="",
        status=AdaptiveScheduleItemStatus.PROPOSED,
    )


class AdaptiveScheduleItemRule(Protocol):
    """A rule a adaptive schedule item must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveScheduleItem) -> list[str]: ...


@dataclass
class AdaptiveScheduleItemScoreRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveScheduleItem) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveScheduleItemNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveScheduleItem) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveScheduleItemCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveScheduleItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveScheduleItemAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveScheduleItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class AdaptiveScheduleItemValidator:
    """Runs every rule of a adaptive schedule item."""

    rules: list[AdaptiveScheduleItemRule]

    def validate(self, item: AdaptiveScheduleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveScheduleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveScheduleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schedule_item_validator() -> AdaptiveScheduleItemValidator:
    return AdaptiveScheduleItemValidator(
        rules=[AdaptiveScheduleItemScoreRangeRule(min=9.6, max=807.2), AdaptiveScheduleItemNameLengthRule(max_length=80), AdaptiveScheduleItemCodeLengthRule(max_length=120), AdaptiveScheduleItemAllowedNameRule(allowed=["scheduled", "weighted"])],
    )


class AdaptiveScheduleItemStore(Protocol):
    """Keeps adaptive schedule items by code."""

    def find(self, code: str) -> AdaptiveScheduleItem | None: ...

    def save(self, item: AdaptiveScheduleItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveScheduleItem]: ...


@dataclass
class MemoryAdaptiveScheduleItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveScheduleItem]
    order: list[str]

    def find(self, code: str) -> AdaptiveScheduleItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveScheduleItem) -> None:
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

    def list(self) -> list[AdaptiveScheduleItem]:
        out: list[AdaptiveScheduleItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schedule_item_store() -> AdaptiveScheduleItemStore:
    return MemoryAdaptiveScheduleItemStore(items={}, order=[])


@dataclass
class CachedAdaptiveScheduleItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveScheduleItemStore
    entries: dict[str, AdaptiveScheduleItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveScheduleItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveScheduleItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveScheduleItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveScheduleItem]:
        return self.inner.list()


def new_cached_adaptive_schedule_item_store(
    inner: MemoryAdaptiveScheduleItemStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveScheduleItemStore:
    return CachedAdaptiveScheduleItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveScheduleItemQuery:
    """Selects adaptive schedule items. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveScheduleItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveScheduleItem]) -> list[AdaptiveScheduleItem]:
        matched: list[AdaptiveScheduleItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schedule_items(
    store: AdaptiveScheduleItemStore,
    query: AdaptiveScheduleItemQuery,
) -> list[AdaptiveScheduleItem]:
    return query.apply(store.list())


class AdaptiveScheduleItemModifier(Protocol):
    """One step of the adaptive schedule item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveScheduleItem, value: float) -> float: ...


@dataclass
class TieredAdaptiveScheduleItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveScheduleItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveScheduleItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveScheduleItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveScheduleItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveScheduleItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveScheduleItemEngine:
    """Runs the adaptive schedule item steps in order and keeps a trace of each."""

    steps: list[AdaptiveScheduleItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveScheduleItem) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveScheduleItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_schedule_item_engine() -> AdaptiveScheduleItemEngine:
    return AdaptiveScheduleItemEngine(
        steps=[TieredAdaptiveScheduleItemAdjuster(bounds=[1077.0, 1753.0, 2052.0], rates=[0.82, 1.07, 1.02]), RoundingAdaptiveScheduleItemAdjuster(step=0.05), PercentAdaptiveScheduleItemAdjuster(percent=12.4)],
        trace=[],
        floor=2.5,
        ceiling=65876.2,
    )


@dataclass
class AdaptiveScheduleItemView:
    """How screens and exports show a adaptive schedule item."""

    code: str
    label_text: str
    notes: str
    cost_text: str
    score: str
    floor_value_text: str
    amount: str
    name: str
    status_label: str


def to_adaptive_schedule_item_view(item: AdaptiveScheduleItem) -> AdaptiveScheduleItemView:
    return AdaptiveScheduleItemView(
        code=truncate(item.code, 80),
        label_text=item.label,
        notes=item.notes,
        cost_text=format(item.cost, ".2f"),
        score=format(item.score, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        amount=format(item.amount, ".2f"),
        name=truncate(item.name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schedule_item_views(items: list[AdaptiveScheduleItem]) -> list[AdaptiveScheduleItemView]:
    views: list[AdaptiveScheduleItemView] = []
    for item in items:
        views.append(to_adaptive_schedule_item_view(item))
    return views


def sum_adaptive_schedule_item_view(view: AdaptiveScheduleItemView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_score = float(view.score)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_cost + parsed_score + parsed_floor_value


@dataclass
class AdaptiveScheduleItemReport:
    """Totals of adaptive schedule items by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_adaptive_schedule_item_report(
    title: str,
    items: list[AdaptiveScheduleItem],
    clock: Clock,
) -> AdaptiveScheduleItemReport:
    groups: dict[str, list[AdaptiveScheduleItem]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveScheduleItem] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return AdaptiveScheduleItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveScheduleItemWorkflow:
    """Moves adaptive schedule items through their life cycle and keeps a journal of what it did."""

    store: AdaptiveScheduleItemStore
    validator: AdaptiveScheduleItemValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveScheduleItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule item {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveScheduleItemStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveScheduleItemStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule item {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_adaptive_schedule_item_workflow(
    store: AdaptiveScheduleItemStore,
    clock: Clock,
) -> AdaptiveScheduleItemWorkflow:
    return AdaptiveScheduleItemWorkflow(
        store=store,
        validator=default_adaptive_schedule_item_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_schedule_item_engine(),
    )


def probe_adaptive_schedule_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-schedule-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_schedule_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54210.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54210.0:
            break
        spent += amount
        accepted += 1
    return accepted
