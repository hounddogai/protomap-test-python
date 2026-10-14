"""Primary schedule items: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryScheduleItemStatus(StrEnum):
    """Where a primary schedule item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryScheduleItem:
    """A primary schedule item. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    feature_name: str
    null_ratio: float
    maximum: float
    cost: float
    column: str
    name: str
    status: PrimaryScheduleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryScheduleItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryScheduleItemStatus) -> bool:
        match self.status:
            case PrimaryScheduleItemStatus.PROPOSED:
                return next_ == PrimaryScheduleItemStatus.REJECTED or next_ == PrimaryScheduleItemStatus.WITHDRAWN
            case PrimaryScheduleItemStatus.APPROVED:
                return next_ == PrimaryScheduleItemStatus.REJECTED
            case PrimaryScheduleItemStatus.REJECTED:
                return next_ == PrimaryScheduleItemStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryScheduleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schedule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(self.maximum * self.null_ratio, 2)

    def copy(self) -> PrimaryScheduleItem:
        return PrimaryScheduleItem(
            code=self.code,
            label=self.label,
            summary=self.summary,
            feature_name=self.feature_name,
            null_ratio=self.null_ratio,
            maximum=self.maximum,
            cost=self.cost,
            column=self.column,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_schedule_item(code: str, label: str) -> PrimaryScheduleItem:
    """Starts a primary schedule item in status proposed."""
    return PrimaryScheduleItem(
        code=code,
        label=label,
        summary="",
        feature_name="",
        null_ratio=0.0,
        maximum=0.0,
        cost=0.0,
        column="",
        name="",
        status=PrimaryScheduleItemStatus.PROPOSED,
    )


class PrimaryScheduleItemRule(Protocol):
    """A rule a primary schedule item must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryScheduleItem) -> list[str]: ...


@dataclass
class PrimaryScheduleItemAllowedColumnRule:
    allowed: list[str]

    def check(self, item: PrimaryScheduleItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is unknown"]
        return []


@dataclass
class PrimaryScheduleItemRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryScheduleItem) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryScheduleItemFeatureNameLengthRule:
    max_length: int

    def check(self, item: PrimaryScheduleItem) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryScheduleItemValidator:
    """Runs every rule of a primary schedule item."""

    rules: list[PrimaryScheduleItemRule]

    def validate(self, item: PrimaryScheduleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryScheduleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryScheduleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_schedule_item_validator() -> PrimaryScheduleItemValidator:
    return PrimaryScheduleItemValidator(
        rules=[PrimaryScheduleItemAllowedColumnRule(allowed=["scheduled", "tiered"]), PrimaryScheduleItemRequiredSummaryRule(message="primary schedule item needs an entry"), PrimaryScheduleItemFeatureNameLengthRule(max_length=64)],
    )


class PrimaryScheduleItemStore(Protocol):
    """Keeps primary schedule items by code."""

    def find(self, code: str) -> PrimaryScheduleItem | None: ...

    def save(self, item: PrimaryScheduleItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryScheduleItem]: ...


@dataclass
class MemoryPrimaryScheduleItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryScheduleItem]
    order: list[str]

    def find(self, code: str) -> PrimaryScheduleItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryScheduleItem) -> None:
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

    def list(self) -> list[PrimaryScheduleItem]:
        out: list[PrimaryScheduleItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_schedule_item_store() -> PrimaryScheduleItemStore:
    return MemoryPrimaryScheduleItemStore(items={}, order=[])


@dataclass
class CachedPrimaryScheduleItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryScheduleItemStore
    entries: dict[str, PrimaryScheduleItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryScheduleItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryScheduleItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryScheduleItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryScheduleItem]:
        return self.inner.list()


def new_cached_primary_schedule_item_store(
    inner: MemoryPrimaryScheduleItemStore,
    ttl: int,
    clock: Clock,
) -> PrimaryScheduleItemStore:
    return CachedPrimaryScheduleItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryScheduleItemQuery:
    """Selects primary schedule items. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryScheduleItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryScheduleItem]) -> list[PrimaryScheduleItem]:
        matched: list[PrimaryScheduleItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_schedule_items(
    store: PrimaryScheduleItemStore,
    query: PrimaryScheduleItemQuery,
) -> list[PrimaryScheduleItem]:
    return query.apply(store.list())


class PrimaryScheduleItemFactor(Protocol):
    """One step of the primary schedule item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryScheduleItem, value: float) -> float: ...


@dataclass
class PercentPrimaryScheduleItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryScheduleItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryScheduleItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryScheduleItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryScheduleItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryScheduleItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryScheduleItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryScheduleItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryScheduleItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryScheduleItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelPrimaryScheduleItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryScheduleItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryScheduleItemEngine:
    """Runs the primary schedule item steps in order and keeps a trace of each."""

    steps: list[PrimaryScheduleItemFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryScheduleItem) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[PrimaryScheduleItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_schedule_item_engine(flags: Registry) -> PrimaryScheduleItemEngine:
    return PrimaryScheduleItemEngine(
        steps=[PercentPrimaryScheduleItemAdjuster(percent=18.6), FlaggedPrimaryScheduleItemAdjuster(flags=flags, flag="primary-schedule-item-capped", percent=-7.4), CapPrimaryScheduleItemAdjuster(cap=49369.0), MinimumPrimaryScheduleItemAdjuster(minimum=36.0), TieredPrimaryScheduleItemAdjuster(bounds=[665.0, 8325.0], rates=[1.05, 1.1]), LabelPrimaryScheduleItemAdjuster(factors={"east": 1.32, "south": 1.33})],
        trace=[],
        floor=0.7,
        ceiling=61842.2,
    )


@dataclass
class PrimaryScheduleItemView:
    """How screens and exports show a primary schedule item."""

    code: str
    label: str
    summary_text: str
    feature_name: str
    null_ratio: str
    maximum: str
    cost_text: str
    column: str
    name: str
    status_label: str


def to_primary_schedule_item_view(item: PrimaryScheduleItem) -> PrimaryScheduleItemView:
    return PrimaryScheduleItemView(
        code=item.code,
        label=item.label,
        summary_text=truncate(item.summary, 64),
        feature_name=item.feature_name,
        null_ratio=format(item.null_ratio, ".2f"),
        maximum=format(item.maximum, ".2f"),
        cost_text=format(item.cost, ".2f"),
        column=item.column,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_primary_schedule_item_views(items: list[PrimaryScheduleItem]) -> list[PrimaryScheduleItemView]:
    views: list[PrimaryScheduleItemView] = []
    for item in items:
        views.append(to_primary_schedule_item_view(item))
    return views


def sum_primary_schedule_item_view(view: PrimaryScheduleItemView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_maximum = float(view.maximum)
    parsed_cost = float(view.cost_text)
    return parsed_null_ratio + parsed_maximum + parsed_cost


@dataclass
class PrimaryScheduleItemManager:
    """Moves primary schedule items through their life cycle and keeps a journal of what it did."""

    store: PrimaryScheduleItemStore
    validator: PrimaryScheduleItemValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryScheduleItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schedule item {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryScheduleItemStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schedule item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryScheduleItemStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schedule item {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_schedule_item_manager(
    store: PrimaryScheduleItemStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryScheduleItemManager:
    return PrimaryScheduleItemManager(
        store=store,
        validator=default_primary_schedule_item_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_schedule_item_engine(flags),
    )


def merge_primary_schedule_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_schedule_item_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def primary_schedule_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
