"""Legacy cursor milestones: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyCursorMilestoneStatus(StrEnum):
    """Where a legacy cursor milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyCursorMilestone:
    """A legacy cursor milestone. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    row_count: int
    name: str
    quantity: int
    status: LegacyCursorMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCursorMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyCursorMilestoneStatus) -> bool:
        match self.status:
            case LegacyCursorMilestoneStatus.PROPOSED:
                match next_:
                    case LegacyCursorMilestoneStatus.REJECTED | LegacyCursorMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case LegacyCursorMilestoneStatus.APPROVED:
                return next_ == LegacyCursorMilestoneStatus.WITHDRAWN
            case LegacyCursorMilestoneStatus.REJECTED:
                match next_:
                    case LegacyCursorMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCursorMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cursor milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy cursor milestone'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.quantity) + float(self.row_count), 2)

    def copy(self) -> LegacyCursorMilestone:
        return LegacyCursorMilestone(
            code=self.code,
            label=self.label,
            segment=self.segment,
            row_count=self.row_count,
            name=self.name,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_cursor_milestone(code: str, label: str) -> LegacyCursorMilestone:
    """Starts a legacy cursor milestone in status proposed."""
    return LegacyCursorMilestone(
        code=code,
        label=label,
        segment="",
        row_count=0,
        name="",
        quantity=0,
        status=LegacyCursorMilestoneStatus.PROPOSED,
    )


class LegacyCursorMilestoneRule(Protocol):
    """A rule a legacy cursor milestone must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCursorMilestone) -> list[str]: ...


@dataclass
class LegacyCursorMilestoneNameLengthRule:
    max_length: int

    def check(self, item: LegacyCursorMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCursorMilestoneQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCursorMilestone) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCursorMilestoneRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCursorMilestone) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LegacyCursorMilestoneRequiredCodeRule:
    message: str

    def check(self, item: LegacyCursorMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCursorMilestoneValidator:
    """Runs every rule of a legacy cursor milestone."""

    rules: list[LegacyCursorMilestoneRule]

    def validate(self, item: LegacyCursorMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCursorMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCursorMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cursor_milestone_validator() -> LegacyCursorMilestoneValidator:
    return LegacyCursorMilestoneValidator(
        rules=[LegacyCursorMilestoneNameLengthRule(max_length=16), LegacyCursorMilestoneQuantityRangeRule(min=120, max=1000), LegacyCursorMilestoneRowCountRangeRule(min=120, max=255), LegacyCursorMilestoneRequiredCodeRule(message="legacy cursor milestone needs a value")],
    )


class LegacyCursorMilestoneStore(Protocol):
    """Keeps legacy cursor milestones by code."""

    def find(self, code: str) -> LegacyCursorMilestone | None: ...

    def save(self, item: LegacyCursorMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCursorMilestone]: ...


@dataclass
class MemoryLegacyCursorMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCursorMilestone]
    order: list[str]

    def find(self, code: str) -> LegacyCursorMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCursorMilestone) -> None:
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

    def list(self) -> list[LegacyCursorMilestone]:
        out: list[LegacyCursorMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cursor_milestone_store() -> LegacyCursorMilestoneStore:
    return MemoryLegacyCursorMilestoneStore(items={}, order=[])


@dataclass
class CachedLegacyCursorMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCursorMilestoneStore
    entries: dict[str, LegacyCursorMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCursorMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCursorMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCursorMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCursorMilestone]:
        return self.inner.list()


def new_cached_legacy_cursor_milestone_store(
    inner: MemoryLegacyCursorMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LegacyCursorMilestoneStore:
    return CachedLegacyCursorMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCursorMilestoneQuery:
    """Selects legacy cursor milestones. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCursorMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCursorMilestone]) -> list[LegacyCursorMilestone]:
        matched: list[LegacyCursorMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cursor_milestones(
    store: LegacyCursorMilestoneStore,
    query: LegacyCursorMilestoneQuery,
) -> list[LegacyCursorMilestone]:
    return query.apply(store.list())


class LegacyCursorMilestoneAdjuster(Protocol):
    """One step of the legacy cursor milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCursorMilestone, value: float) -> float: ...


@dataclass
class LegacyCursorMilestoneRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: LegacyCursorMilestone, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingLegacyCursorMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCursorMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyCursorMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCursorMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentLegacyCursorMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LegacyCursorMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyCursorMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCursorMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyCursorMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCursorMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyCursorMilestoneEngine:
    """Runs the legacy cursor milestone steps in order and keeps a trace of each."""

    steps: list[LegacyCursorMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyCursorMilestone) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCursorMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_cursor_milestone_engine() -> LegacyCursorMilestoneEngine:
    return LegacyCursorMilestoneEngine(
        steps=[LegacyCursorMilestoneRowCountOffsetAdjuster(weight=1.29), RoundingLegacyCursorMilestoneAdjuster(step=1.0), TieredLegacyCursorMilestoneAdjuster(bounds=[612.0, 9041.0], rates=[1.02, 1.09]), SegmentLegacyCursorMilestoneAdjuster(factors={"south": 0.98}), PercentLegacyCursorMilestoneAdjuster(percent=14.9), MinimumLegacyCursorMilestoneAdjuster(minimum=26.1)],
        trace=[],
        floor=2.6,
        ceiling=48007.5,
    )


@dataclass
class LegacyCursorMilestoneView:
    """How screens and exports show a legacy cursor milestone."""

    code: str
    label: str
    segment_text: str
    row_count_text: str
    name: str
    quantity_text: str
    status_label: str


def to_legacy_cursor_milestone_view(item: LegacyCursorMilestone) -> LegacyCursorMilestoneView:
    return LegacyCursorMilestoneView(
        code=item.code,
        label=truncate(item.label, 40),
        segment_text=item.segment,
        row_count_text=str(item.row_count),
        name=item.name,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cursor_milestone_views(items: list[LegacyCursorMilestone]) -> list[LegacyCursorMilestoneView]:
    views: list[LegacyCursorMilestoneView] = []
    for item in items:
        views.append(to_legacy_cursor_milestone_view(item))
    return views


def sum_legacy_cursor_milestone_view(view: LegacyCursorMilestoneView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_row_count) + float(parsed_quantity)


@dataclass
class LegacyCursorMilestoneManager:
    """Moves legacy cursor milestones through their life cycle and keeps a journal of what it did."""

    store: LegacyCursorMilestoneStore
    validator: LegacyCursorMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: LegacyCursorMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCursorMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCursorMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_legacy_cursor_milestone_manager(
    store: LegacyCursorMilestoneStore,
    clock: Clock,
) -> LegacyCursorMilestoneManager:
    return LegacyCursorMilestoneManager(
        store=store,
        validator=default_legacy_cursor_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_cursor_milestone_engine(),
    )


def legacy_cursor_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_cursor_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 119.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 119.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_cursor_milestone_code(code: str) -> str:
    """Puts a legacy cursor milestone code in its canonical LCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCM-"):
        return clean
    return f"LCM-{clean.replace(' ', '-')}"
