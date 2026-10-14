"""Regional metric items: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalMetricItemStatus(StrEnum):
    """Where a regional metric item is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalMetricItem:
    """A regional metric item. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    active: bool
    column: str
    approved: bool
    pinned: bool
    cost: float
    retries: int
    status: RegionalMetricItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricItemStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricItemStatus) -> bool:
        match self.status:
            case RegionalMetricItemStatus.REQUESTED:
                match next_:
                    case RegionalMetricItemStatus.EXPIRED:
                        return True
                return False
            case RegionalMetricItemStatus.GRANTED:
                return next_ == RegionalMetricItemStatus.REVOKED
            case RegionalMetricItemStatus.REVOKED:
                return next_ == RegionalMetricItemStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalMetricItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_volume(self) -> float:
        return round(self.cost - float(self.quantity), 2)

    def copy(self) -> RegionalMetricItem:
        return RegionalMetricItem(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            active=self.active,
            column=self.column,
            approved=self.approved,
            pinned=self.pinned,
            cost=self.cost,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_metric_item(code: str, label: str) -> RegionalMetricItem:
    """Starts a regional metric item in status requested."""
    return RegionalMetricItem(
        code=code,
        label=label,
        quantity=0,
        active=False,
        column="",
        approved=False,
        pinned=False,
        cost=0.0,
        retries=0,
        status=RegionalMetricItemStatus.REQUESTED,
    )


class RegionalMetricItemRule(Protocol):
    """A rule a regional metric item must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricItem) -> list[str]: ...


@dataclass
class RegionalMetricItemColumnLengthRule:
    max_length: int

    def check(self, item: RegionalMetricItem) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricItemAllowedColumnRule:
    allowed: list[str]

    def check(self, item: RegionalMetricItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is blocked"]
        return []


@dataclass
class RegionalMetricItemCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMetricItem) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMetricItemRequiredColumnRule:
    message: str

    def check(self, item: RegionalMetricItem) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricItemValidator:
    """Runs every rule of a regional metric item."""

    rules: list[RegionalMetricItemRule]

    def validate(self, item: RegionalMetricItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMetricItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_item_validator() -> RegionalMetricItemValidator:
    return RegionalMetricItemValidator(
        rules=[RegionalMetricItemColumnLengthRule(max_length=120), RegionalMetricItemAllowedColumnRule(allowed=[]), RegionalMetricItemCostRangeRule(min=6.1, max=490.7), RegionalMetricItemRequiredColumnRule(message="regional metric item needs this field")],
    )


class RegionalMetricItemStore(Protocol):
    """Keeps regional metric items by code."""

    def find(self, code: str) -> RegionalMetricItem | None: ...

    def save(self, item: RegionalMetricItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMetricItem]: ...


@dataclass
class MemoryRegionalMetricItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMetricItem]
    order: list[str]

    def find(self, code: str) -> RegionalMetricItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMetricItem) -> None:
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

    def list(self) -> list[RegionalMetricItem]:
        out: list[RegionalMetricItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_metric_item_store() -> RegionalMetricItemStore:
    return MemoryRegionalMetricItemStore(items={}, order=[])


@dataclass
class CachedRegionalMetricItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMetricItemStore
    entries: dict[str, RegionalMetricItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMetricItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMetricItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMetricItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMetricItem]:
        return self.inner.list()


def new_cached_regional_metric_item_store(
    inner: MemoryRegionalMetricItemStore,
    ttl: int,
    clock: Clock,
) -> RegionalMetricItemStore:
    return CachedRegionalMetricItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMetricItemQuery:
    """Selects regional metric items. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMetricItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMetricItem]) -> list[RegionalMetricItem]:
        matched: list[RegionalMetricItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_metric_items(
    store: RegionalMetricItemStore,
    query: RegionalMetricItemQuery,
) -> list[RegionalMetricItem]:
    return query.apply(store.list())


class RegionalMetricItemAdjuster(Protocol):
    """One step of the regional metric item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMetricItem, value: float) -> float: ...


@dataclass
class RegionalMetricItemCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: RegionalMetricItem, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class MinimumRegionalMetricItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalMetricItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelRegionalMetricItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalMetricItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalMetricItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMetricItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalMetricItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMetricItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalMetricItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMetricItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalMetricItemEngine:
    """Runs the regional metric item steps in order and keeps a trace of each."""

    steps: list[RegionalMetricItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalMetricItem) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[RegionalMetricItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_metric_item_engine() -> RegionalMetricItemEngine:
    return RegionalMetricItemEngine(
        steps=[RegionalMetricItemCostOffsetAdjuster(weight=1.09), MinimumRegionalMetricItemAdjuster(minimum=33.2), LabelRegionalMetricItemAdjuster(factors={"south": 0.74}), CapRegionalMetricItemAdjuster(cap=11855.0), TieredRegionalMetricItemAdjuster(bounds=[995.0, 1587.0, 1840.0, 4106.0], rates=[0.99, 0.84, 0.85, 0.82]), RoundingRegionalMetricItemAdjuster(step=0.1)],
        trace=[],
        floor=3.7,
        ceiling=25550.1,
    )


@dataclass
class RegionalMetricItemView:
    """How screens and exports show a regional metric item."""

    code_text: str
    label_text: str
    quantity: str
    active: str
    column: str
    approved: str
    pinned: str
    cost: str
    retries: str
    status_label: str


def to_regional_metric_item_view(item: RegionalMetricItem) -> RegionalMetricItemView:
    return RegionalMetricItemView(
        code_text=item.code,
        label_text=item.label,
        quantity=str(item.quantity),
        active=f"{item.active}",
        column=truncate(item.column, 40),
        approved=f"{item.approved}",
        pinned=f"{item.pinned}",
        cost=format(item.cost, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_regional_metric_item_views(items: list[RegionalMetricItem]) -> list[RegionalMetricItemView]:
    views: list[RegionalMetricItemView] = []
    for item in items:
        views.append(to_regional_metric_item_view(item))
    return views


def sum_regional_metric_item_view(view: RegionalMetricItemView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_cost = float(view.cost)
    parsed_retries = int(view.retries)
    return float(parsed_quantity) + parsed_cost + float(parsed_retries)


@dataclass
class RegionalMetricItemService:
    """Moves regional metric items through their life cycle and keeps a journal of what it did."""

    store: RegionalMetricItemStore
    validator: RegionalMetricItemValidator
    clock: Clock
    journal: list[str]
    engine: RegionalMetricItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional metric item {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMetricItemStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional metric item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMetricItemStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional metric item {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_regional_metric_item_service(store: RegionalMetricItemStore, clock: Clock) -> RegionalMetricItemService:
    return RegionalMetricItemService(
        store=store,
        validator=default_regional_metric_item_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_metric_item_engine(),
    )


def merge_regional_metric_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_metric_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
