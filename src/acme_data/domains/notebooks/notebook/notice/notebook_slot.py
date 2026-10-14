"""Notebook slots: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.slot.regional_snapshot_tier import regional_snapshot_tier_weight
from acme_data.domains.notebooks.snapshot.slot.strict_snapshot_rule import StrictSnapshotRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class NotebookSlotStatus(StrEnum):
    """Where a notebook slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class NotebookSlot:
    """A notebook slot as the notebook team keeps it."""

    code: str
    label: str
    weight: float
    grace_days: int
    freshness_hours: int
    pinned: bool
    approved: bool
    quantity: int
    discount: float
    segment: str
    status: NotebookSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: NotebookSlotStatus) -> bool:
        match self.status:
            case NotebookSlotStatus.PLANNED:
                return next_ == NotebookSlotStatus.COMPLETED or next_ == NotebookSlotStatus.CANCELLED
            case NotebookSlotStatus.SCHEDULED:
                match next_:
                    case NotebookSlotStatus.IN_PROGRESS | NotebookSlotStatus.CANCELLED:
                        return True
                return False
            case NotebookSlotStatus.IN_PROGRESS:
                return next_ == NotebookSlotStatus.COMPLETED
            case NotebookSlotStatus.COMPLETED:
                return next_ == NotebookSlotStatus.CANCELLED
        return False

    def move_to(self, next_: NotebookSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'notebook slot'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.discount + self.weight, 2)

    def copy(self) -> NotebookSlot:
        return NotebookSlot(
            code=self.code,
            label=self.label,
            weight=self.weight,
            grace_days=self.grace_days,
            freshness_hours=self.freshness_hours,
            pinned=self.pinned,
            approved=self.approved,
            quantity=self.quantity,
            discount=self.discount,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_notebook_slot(code: str, label: str) -> NotebookSlot:
    """Starts a notebook slot in status planned."""
    return NotebookSlot(
        code=code,
        label=label,
        weight=0.0,
        grace_days=0,
        freshness_hours=0,
        pinned=False,
        approved=False,
        quantity=0,
        discount=0.0,
        segment="",
        status=NotebookSlotStatus.PLANNED,
    )


class NotebookSlotRule(Protocol):
    """A rule a notebook slot must pass. Check returns its problems, or none."""

    def check(self, item: NotebookSlot) -> list[str]: ...


@dataclass
class NotebookSlotCodePrefixRule:
    prefix: str

    def check(self, item: NotebookSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookSlotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: NotebookSlot) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class NotebookSlotCodeLengthRule:
    max_length: int

    def check(self, item: NotebookSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookSlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: NotebookSlot) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookSlotValidator:
    """Runs every rule of a notebook slot."""

    rules: list[NotebookSlotRule]

    def validate(self, item: NotebookSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_slot_validator() -> NotebookSlotValidator:
    return NotebookSlotValidator(
        rules=[NotebookSlotCodePrefixRule(prefix="OPS"), NotebookSlotFreshnessHoursRangeRule(min=80, max=255), NotebookSlotCodeLengthRule(max_length=120), NotebookSlotQuantityRangeRule(min=16, max=255)],
    )


class NotebookSlotStore(Protocol):
    """Keeps notebook slots by code."""

    def find(self, code: str) -> NotebookSlot | None: ...

    def save(self, item: NotebookSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookSlot]: ...


@dataclass
class MemoryNotebookSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookSlot]
    order: list[str]

    def find(self, code: str) -> NotebookSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookSlot) -> None:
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

    def list(self) -> list[NotebookSlot]:
        out: list[NotebookSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_slot_store() -> NotebookSlotStore:
    return MemoryNotebookSlotStore(items={}, order=[])


@dataclass
class CachedNotebookSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookSlotStore
    entries: dict[str, NotebookSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookSlot]:
        return self.inner.list()


def new_cached_notebook_slot_store(inner: MemoryNotebookSlotStore, ttl: int, clock: Clock) -> NotebookSlotStore:
    return CachedNotebookSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookSlotQuery:
    """Selects notebook slots. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookSlot]) -> list[NotebookSlot]:
        matched: list[NotebookSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_slots(store: NotebookSlotStore, query: NotebookSlotQuery) -> list[NotebookSlot]:
    return query.apply(store.list())


class NotebookSlotAdjuster(Protocol):
    """One step of the notebook slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookSlot, value: float) -> float: ...


@dataclass
class CapNotebookSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumNotebookSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedNotebookSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentNotebookSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: NotebookSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentNotebookSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookSlotEngine:
    """Runs the notebook slot steps in order and keeps a trace of each."""

    steps: list[NotebookSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookSlot) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_slot_engine(flags: Registry) -> NotebookSlotEngine:
    return NotebookSlotEngine(
        steps=[CapNotebookSlotAdjuster(cap=11659.0), MinimumNotebookSlotAdjuster(minimum=38.7), FlaggedNotebookSlotAdjuster(flags=flags, flag="notebook-slot-legacy", percent=-1.2), SegmentNotebookSlotAdjuster(factors={"south": 0.85, "west": 1.35}), PercentNotebookSlotAdjuster(percent=4.4)],
        trace=[],
        floor=0.3,
        ceiling=43416.2,
    )


@dataclass
class NotebookSlotView:
    """How screens and exports show a notebook slot."""

    code: str
    label: str
    weight_text: str
    grace_days: str
    freshness_hours_text: str
    pinned: str
    approved_text: str
    quantity_text: str
    discount_text: str
    segment_text: str
    status_label: str


def to_notebook_slot_view(item: NotebookSlot) -> NotebookSlotView:
    return NotebookSlotView(
        code=item.code,
        label=truncate(item.label, 64),
        weight_text=format(item.weight, ".2f"),
        grace_days=str(item.grace_days),
        freshness_hours_text=str(item.freshness_hours),
        pinned=f"{item.pinned}",
        approved_text=f"{item.approved}",
        quantity_text=str(item.quantity),
        discount_text=format(item.discount, ".2f"),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_notebook_slot_views(items: list[NotebookSlot]) -> list[NotebookSlotView]:
    views: list[NotebookSlotView] = []
    for item in items:
        views.append(to_notebook_slot_view(item))
    return views


def sum_notebook_slot_view(view: NotebookSlotView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_grace_days = int(view.grace_days)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_weight + float(parsed_grace_days) + float(parsed_freshness_hours)


def probe_notebook_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91239.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91239.0:
            break
        spent += amount
        accepted += 1
    return accepted


def notebook_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_strict_snapshot_rules_for_slot(items: list[StrictSnapshotRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_notebook_slots_from_rule(items: list[StrictSnapshotRule]) -> list[NotebookSlot]:
    out: list[NotebookSlot] = []
    for item in items:
        derived = new_notebook_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_notebook_slot(item: NotebookSlot) -> float:
    return regional_snapshot_tier_weight(1, True)
