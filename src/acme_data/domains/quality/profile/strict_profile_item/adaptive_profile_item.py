"""Adaptive profile items: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveProfileItemStatus(StrEnum):
    """Where a adaptive profile item is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveProfileItem:
    """The record of a adaptive profile item and its current status."""

    code: str
    title: str
    discount: float
    window_days: int
    description: str
    quantity: int
    drift: float
    phone: str
    locale: str
    reviewer: str
    status: AdaptiveProfileItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfileItemStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfileItemStatus) -> bool:
        match self.status:
            case AdaptiveProfileItemStatus.DRAFT:
                match next_:
                    case AdaptiveProfileItemStatus.CLOSED:
                        return True
                return False
            case AdaptiveProfileItemStatus.PENDING:
                return next_ == AdaptiveProfileItemStatus.SUSPENDED or next_ == AdaptiveProfileItemStatus.CLOSED
            case AdaptiveProfileItemStatus.ACTIVE:
                match next_:
                    case AdaptiveProfileItemStatus.CLOSED:
                        return True
                return False
            case AdaptiveProfileItemStatus.SUSPENDED:
                match next_:
                    case AdaptiveProfileItemStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveProfileItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.window_days) + self.drift, 2)

    def copy(self) -> AdaptiveProfileItem:
        return AdaptiveProfileItem(
            code=self.code,
            title=self.title,
            discount=self.discount,
            window_days=self.window_days,
            description=self.description,
            quantity=self.quantity,
            drift=self.drift,
            phone=self.phone,
            locale=self.locale,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_profile_item(code: str, title: str) -> AdaptiveProfileItem:
    """Starts a adaptive profile item in status draft."""
    return AdaptiveProfileItem(
        code=code,
        title=title,
        discount=0.0,
        window_days=0,
        description="",
        quantity=0,
        drift=0.0,
        phone="",
        locale="",
        reviewer="",
        status=AdaptiveProfileItemStatus.DRAFT,
    )


class AdaptiveProfileItemRule(Protocol):
    """A rule a adaptive profile item must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfileItem) -> list[str]: ...


@dataclass
class AdaptiveProfileItemRequiredDescriptionRule:
    message: str

    def check(self, item: AdaptiveProfileItem) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileItemDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveProfileItem) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveProfileItemCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveProfileItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveProfileItemRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveProfileItem) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileItemValidator:
    """Runs every rule of a adaptive profile item."""

    rules: list[AdaptiveProfileItemRule]

    def validate(self, item: AdaptiveProfileItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveProfileItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfileItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_item_validator() -> AdaptiveProfileItemValidator:
    return AdaptiveProfileItemValidator(
        rules=[AdaptiveProfileItemRequiredDescriptionRule(message="adaptive profile item needs a value"), AdaptiveProfileItemDriftRangeRule(min=2.3, max=4110.9), AdaptiveProfileItemCodeLengthRule(max_length=80), AdaptiveProfileItemRequiredTitleRule(message="adaptive profile item needs an entry")],
    )


class AdaptiveProfileItemStore(Protocol):
    """Keeps adaptive profile items by code."""

    def find(self, code: str) -> AdaptiveProfileItem | None: ...

    def save(self, item: AdaptiveProfileItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveProfileItem]: ...


@dataclass
class MemoryAdaptiveProfileItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveProfileItem]
    order: list[str]

    def find(self, code: str) -> AdaptiveProfileItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveProfileItem) -> None:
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

    def list(self) -> list[AdaptiveProfileItem]:
        out: list[AdaptiveProfileItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_profile_item_store() -> AdaptiveProfileItemStore:
    return MemoryAdaptiveProfileItemStore(items={}, order=[])


@dataclass
class CachedAdaptiveProfileItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveProfileItemStore
    entries: dict[str, AdaptiveProfileItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveProfileItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveProfileItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveProfileItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveProfileItem]:
        return self.inner.list()


def new_cached_adaptive_profile_item_store(
    inner: MemoryAdaptiveProfileItemStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveProfileItemStore:
    return CachedAdaptiveProfileItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveProfileItemQuery:
    """Selects adaptive profile items. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveProfileItem) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveProfileItem]) -> list[AdaptiveProfileItem]:
        matched: list[AdaptiveProfileItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_profile_items(
    store: AdaptiveProfileItemStore,
    query: AdaptiveProfileItemQuery,
) -> list[AdaptiveProfileItem]:
    return query.apply(store.list())


class AdaptiveProfileItemModifier(Protocol):
    """One step of the adaptive profile item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveProfileItem, value: float) -> float: ...


@dataclass
class MinimumAdaptiveProfileItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveProfileItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveProfileItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveProfileItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveProfileItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveProfileItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAdaptiveProfileItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveProfileItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveProfileItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveProfileItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveProfileItemDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: AdaptiveProfileItem, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class AdaptiveProfileItemEngine:
    """Runs the adaptive profile item steps in order and keeps a trace of each."""

    steps: list[AdaptiveProfileItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveProfileItem) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveProfileItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_profile_item_engine(flags: Registry) -> AdaptiveProfileItemEngine:
    return AdaptiveProfileItemEngine(
        steps=[MinimumAdaptiveProfileItemAdjuster(minimum=8.0), TieredAdaptiveProfileItemAdjuster(bounds=[2155.0, 9116.0, 9862.0], rates=[1.04, 0.86, 1.11]), PercentAdaptiveProfileItemAdjuster(percent=-16.1), FlaggedAdaptiveProfileItemAdjuster(flags=flags, flag="adaptive-profile-item-weighted", percent=6.3), RoundingAdaptiveProfileItemAdjuster(step=0.05), AdaptiveProfileItemDiscountOffsetAdjuster(weight=0.46)],
        trace=[],
        floor=4.4,
        ceiling=54496.6,
    )


@dataclass
class AdaptiveProfileItemView:
    """How screens and exports show a adaptive profile item."""

    code: str
    title: str
    discount_text: str
    window_days_text: str
    description: str
    quantity_text: str
    drift: str
    phone: str
    locale: str
    reviewer_text: str
    status_label: str


def to_adaptive_profile_item_view(item: AdaptiveProfileItem) -> AdaptiveProfileItemView:
    return AdaptiveProfileItemView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 64),
        discount_text=format(item.discount, ".2f"),
        window_days_text=str(item.window_days),
        description=item.description,
        quantity_text=str(item.quantity),
        drift=format(item.drift, ".2f"),
        phone=item.phone,
        locale=truncate(item.locale, 64),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_profile_item_views(items: list[AdaptiveProfileItem]) -> list[AdaptiveProfileItemView]:
    views: list[AdaptiveProfileItemView] = []
    for item in items:
        views.append(to_adaptive_profile_item_view(item))
    return views


def sum_adaptive_profile_item_view(view: AdaptiveProfileItemView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_window_days = int(view.window_days_text)
    parsed_quantity = int(view.quantity_text)
    return parsed_discount + float(parsed_window_days) + float(parsed_quantity)


@dataclass
class AdaptiveProfileItemReport:
    """Totals of adaptive profile items by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_adaptive_profile_item_report(
    title: str,
    items: list[AdaptiveProfileItem],
    clock: Clock,
) -> AdaptiveProfileItemReport:
    groups: dict[str, list[AdaptiveProfileItem]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveProfileItem] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return AdaptiveProfileItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveProfileItemService:
    """Moves adaptive profile items through their life cycle and keeps a journal of what it did."""

    store: AdaptiveProfileItemStore
    validator: AdaptiveProfileItemValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveProfileItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile item {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveProfileItemStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveProfileItemStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile item {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_profile_item_service(
    store: AdaptiveProfileItemStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveProfileItemService:
    return AdaptiveProfileItemService(
        store=store,
        validator=default_adaptive_profile_item_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_profile_item_engine(flags),
    )


def merge_adaptive_profile_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_profile_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def adaptive_profile_item_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
