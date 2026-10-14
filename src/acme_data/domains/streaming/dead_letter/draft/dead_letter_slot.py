"""Dead letter slots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class DeadLetterSlotStatus(StrEnum):
    """Where a dead letter slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeadLetterSlot:
    """One dead letter slot, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    external_ref: str
    ratio: float
    margin: float
    visible: bool
    dataset_id: str
    status: DeadLetterSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterSlotStatus) -> bool:
        match self.status:
            case DeadLetterSlotStatus.DRAFT:
                return next_ == DeadLetterSlotStatus.SUSPENDED
            case DeadLetterSlotStatus.PENDING:
                match next_:
                    case DeadLetterSlotStatus.CLOSED:
                        return True
                return False
            case DeadLetterSlotStatus.ACTIVE:
                return next_ == DeadLetterSlotStatus.SUSPENDED
            case DeadLetterSlotStatus.SUSPENDED:
                match next_:
                    case DeadLetterSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.margin * self.ratio, 2)

    def copy(self) -> DeadLetterSlot:
        return DeadLetterSlot(
            code=self.code,
            title=self.title,
            currency=self.currency,
            external_ref=self.external_ref,
            ratio=self.ratio,
            margin=self.margin,
            visible=self.visible,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_slot(code: str, title: str) -> DeadLetterSlot:
    """Starts a dead letter slot in status draft."""
    return DeadLetterSlot(
        code=code,
        title=title,
        currency="",
        external_ref="",
        ratio=0.0,
        margin=0.0,
        visible=False,
        dataset_id="",
        status=DeadLetterSlotStatus.DRAFT,
    )


class DeadLetterSlotRule(Protocol):
    """A rule a dead letter slot must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterSlot) -> list[str]: ...


@dataclass
class DeadLetterSlotVisibleGuardRule:
    limit: float

    def check(self, item: DeadLetterSlot) -> list[str]:
        if item.visible and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class DeadLetterSlotRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterSlot) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeadLetterSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class DeadLetterSlotValidator:
    """Runs every rule of a dead letter slot."""

    rules: list[DeadLetterSlotRule]

    def validate(self, item: DeadLetterSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_slot_validator() -> DeadLetterSlotValidator:
    return DeadLetterSlotValidator(
        rules=[DeadLetterSlotVisibleGuardRule(limit=5.0), DeadLetterSlotRatioRangeRule(min=5.6, max=1261.4), DeadLetterSlotAllowedCodeRule(allowed=[])],
    )


class DeadLetterSlotStore(Protocol):
    """Keeps dead letter slots by code."""

    def find(self, code: str) -> DeadLetterSlot | None: ...

    def save(self, item: DeadLetterSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterSlot]: ...


@dataclass
class MemoryDeadLetterSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterSlot]
    order: list[str]

    def find(self, code: str) -> DeadLetterSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterSlot) -> None:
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

    def list(self) -> list[DeadLetterSlot]:
        out: list[DeadLetterSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_slot_store() -> DeadLetterSlotStore:
    return MemoryDeadLetterSlotStore(items={}, order=[])


@dataclass
class CachedDeadLetterSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterSlotStore
    entries: dict[str, DeadLetterSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterSlot]:
        return self.inner.list()


def new_cached_dead_letter_slot_store(
    inner: MemoryDeadLetterSlotStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterSlotStore:
    return CachedDeadLetterSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterSlotQuery:
    """Selects dead letter slots. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterSlot]) -> list[DeadLetterSlot]:
        matched: list[DeadLetterSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_slots(store: DeadLetterSlotStore, query: DeadLetterSlotQuery) -> list[DeadLetterSlot]:
    return query.apply(store.list())


class DeadLetterSlotAdjuster(Protocol):
    """One step of the dead letter slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterSlot, value: float) -> float: ...


@dataclass
class TitleDeadLetterSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeadLetterSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDeadLetterSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeadLetterSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDeadLetterSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeadLetterSlotRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: DeadLetterSlot, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class TieredDeadLetterSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeadLetterSlotEngine:
    """Runs the dead letter slot steps in order and keeps a trace of each."""

    steps: list[DeadLetterSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeadLetterSlot) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dead_letter_slot_engine() -> DeadLetterSlotEngine:
    return DeadLetterSlotEngine(
        steps=[TitleDeadLetterSlotAdjuster(factors={"south": 0.93, "retail": 1.38}), PercentDeadLetterSlotAdjuster(percent=0.8), CapDeadLetterSlotAdjuster(cap=9197.0), MinimumDeadLetterSlotAdjuster(minimum=10.5), DeadLetterSlotRatioOffsetAdjuster(weight=1.31), TieredDeadLetterSlotAdjuster(bounds=[3121.0, 6376.0], rates=[1.07, 1.0])],
        trace=[],
        floor=4.2,
        ceiling=77128.6,
    )


@dataclass
class DeadLetterSlotView:
    """How screens and exports show a dead letter slot."""

    code_text: str
    title: str
    currency: str
    external_ref_text: str
    ratio: str
    margin: str
    visible_text: str
    dataset_id: str
    status_label: str


def to_dead_letter_slot_view(item: DeadLetterSlot) -> DeadLetterSlotView:
    return DeadLetterSlotView(
        code_text=item.code,
        title=item.title,
        currency=item.currency,
        external_ref_text=item.external_ref,
        ratio=format(item.ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        visible_text=f"{item.visible}",
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_slot_views(items: list[DeadLetterSlot]) -> list[DeadLetterSlotView]:
    views: list[DeadLetterSlotView] = []
    for item in items:
        views.append(to_dead_letter_slot_view(item))
    return views


def sum_dead_letter_slot_view(view: DeadLetterSlotView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_margin = float(view.margin)
    return parsed_ratio + parsed_margin


def dead_letter_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dead_letter_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20114.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20114.0:
            break
        spent += amount
        accepted += 1
    return accepted
