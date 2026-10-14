"""Mapping items: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.budget.sync_run_budget import sync_run_budget_weight
from acme_data.domains.ingestion.sync_run.budget.sync_run_record import SyncRunRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MappingItemStatus(StrEnum):
    """Where a mapping item is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MappingItem:
    """The record of a mapping item and its current status."""

    code: str
    title: str
    quantity: int
    locale: str
    drift: float
    name: str
    attributes: dict[str, str]
    description: str
    created_at: int
    status: MappingItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingItemStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MappingItemStatus) -> bool:
        match self.status:
            case MappingItemStatus.REQUESTED:
                return next_ == MappingItemStatus.GRANTED
            case MappingItemStatus.GRANTED:
                return next_ == MappingItemStatus.REVOKED
            case MappingItemStatus.REVOKED:
                match next_:
                    case MappingItemStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'mapping item'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(self.drift * float(self.created_at), 2)

    def copy(self) -> MappingItem:
        return MappingItem(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            locale=self.locale,
            drift=self.drift,
            name=self.name,
            attributes=self.attributes,
            description=self.description,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_mapping_item(code: str, title: str) -> MappingItem:
    """Starts a mapping item in status requested."""
    return MappingItem(
        code=code,
        title=title,
        quantity=0,
        locale="",
        drift=0.0,
        name="",
        attributes={},
        description="",
        created_at=0,
        status=MappingItemStatus.REQUESTED,
    )


class MappingItemRule(Protocol):
    """A rule a mapping item must pass. Check returns its problems, or none."""

    def check(self, item: MappingItem) -> list[str]: ...


@dataclass
class MappingItemRequiredLocaleRule:
    message: str

    def check(self, item: MappingItem) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingItemLocaleLengthRule:
    max_length: int

    def check(self, item: MappingItem) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingItemRequiredTitleRule:
    message: str

    def check(self, item: MappingItem) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingItemCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingItem) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class MappingItemQuantityRangeRule:
    min: int
    max: int

    def check(self, item: MappingItem) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class MappingItemTitleLengthRule:
    max_length: int

    def check(self, item: MappingItem) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingItemValidator:
    """Runs every rule of a mapping item."""

    rules: list[MappingItemRule]

    def validate(self, item: MappingItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_item_validator() -> MappingItemValidator:
    return MappingItemValidator(
        rules=[MappingItemRequiredLocaleRule(message="mapping item needs an entry"), MappingItemLocaleLengthRule(max_length=32), MappingItemRequiredTitleRule(message="mapping item needs this field"), MappingItemCreatedAtRangeRule(min=32, max=86400), MappingItemQuantityRangeRule(min=16, max=80), MappingItemTitleLengthRule(max_length=86400)],
    )


class MappingItemStore(Protocol):
    """Keeps mapping items by code."""

    def find(self, code: str) -> MappingItem | None: ...

    def save(self, item: MappingItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingItem]: ...


@dataclass
class MemoryMappingItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingItem]
    order: list[str]

    def find(self, code: str) -> MappingItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingItem) -> None:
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

    def list(self) -> list[MappingItem]:
        out: list[MappingItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_item_store() -> MappingItemStore:
    return MemoryMappingItemStore(items={}, order=[])


@dataclass
class CachedMappingItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingItemStore
    entries: dict[str, MappingItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingItem]:
        return self.inner.list()


def new_cached_mapping_item_store(inner: MemoryMappingItemStore, ttl: int, clock: Clock) -> MappingItemStore:
    return CachedMappingItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingItemQuery:
    """Selects mapping items. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingItem) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingItem]) -> list[MappingItem]:
        matched: list[MappingItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_items(store: MappingItemStore, query: MappingItemQuery) -> list[MappingItem]:
    return query.apply(store.list())


class MappingItemStep(Protocol):
    """One step of the mapping item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingItem, value: float) -> float: ...


@dataclass
class RoundingMappingItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMappingItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMappingItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumMappingItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleMappingItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: MappingItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentMappingItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingItemEngine:
    """Runs the mapping item steps in order and keeps a trace of each."""

    steps: list[MappingItemStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingItem) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_item_engine(flags: Registry) -> MappingItemEngine:
    return MappingItemEngine(
        steps=[RoundingMappingItemAdjuster(step=0.1), FlaggedMappingItemAdjuster(flags=flags, flag="mapping-item-scheduled", percent=-8.8), TieredMappingItemAdjuster(bounds=[3066.0, 9439.0], rates=[0.87, 1.11]), MinimumMappingItemAdjuster(minimum=41.2), LocaleMappingItemAdjuster(factors={"south": 0.79, "online": 0.72}), PercentMappingItemAdjuster(percent=-5.4)],
        trace=[],
        floor=1.7,
        ceiling=49097.7,
    )


@dataclass
class MappingItemView:
    """How screens and exports show a mapping item."""

    code: str
    title: str
    quantity: str
    locale: str
    drift: str
    name: str
    description: str
    created_at: str
    status_label: str


def to_mapping_item_view(item: MappingItem) -> MappingItemView:
    return MappingItemView(
        code=truncate(item.code, 64),
        title=item.title,
        quantity=str(item.quantity),
        locale=truncate(item.locale, 80),
        drift=format(item.drift, ".2f"),
        name=item.name,
        description=item.description,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_item_views(items: list[MappingItem]) -> list[MappingItemView]:
    views: list[MappingItemView] = []
    for item in items:
        views.append(to_mapping_item_view(item))
    return views


def sum_mapping_item_view(view: MappingItemView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_drift = float(view.drift)
    parsed_created_at = int(view.created_at)
    return float(parsed_quantity) + parsed_drift + float(parsed_created_at)


def mapping_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13508.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13508.0:
            break
        spent += amount
        accepted += 1
    return accepted


def mapping_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_mapping_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_mapping_item_code(code: str) -> str:
    """Puts a mapping item code in its canonical MI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MI-"):
        return clean
    return f"MI-{clean.replace(' ', '-')}"


def summarize_sync_run_records_for_item(items: list[SyncRunRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_mapping_items_from_record(items: list[SyncRunRecord]) -> list[MappingItem]:
    out: list[MappingItem] = []
    for item in items:
        derived = new_mapping_item(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_mapping_item(item: MappingItem) -> float:
    return sync_run_budget_weight(9, True)
