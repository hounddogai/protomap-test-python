"""Default profile items: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultProfileItemStatus(StrEnum):
    """Where a default profile item is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultProfileItem:
    """A default profile item. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    updated_at: int
    minimum: float
    floor_value: float
    job_id: str
    column: str
    margin: float
    contact_email: str
    status: DefaultProfileItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultProfileItemStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultProfileItemStatus) -> bool:
        match self.status:
            case DefaultProfileItemStatus.DRAFT:
                return next_ == DefaultProfileItemStatus.CLOSED
            case DefaultProfileItemStatus.PENDING:
                match next_:
                    case DefaultProfileItemStatus.ACTIVE | DefaultProfileItemStatus.CLOSED:
                        return True
                return False
            case DefaultProfileItemStatus.ACTIVE:
                match next_:
                    case DefaultProfileItemStatus.CLOSED:
                        return True
                return False
            case DefaultProfileItemStatus.SUSPENDED:
                match next_:
                    case DefaultProfileItemStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultProfileItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default profile item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.updated_at) - self.floor_value, 2)

    def copy(self) -> DefaultProfileItem:
        return DefaultProfileItem(
            code=self.code,
            title=self.title,
            tags=self.tags,
            updated_at=self.updated_at,
            minimum=self.minimum,
            floor_value=self.floor_value,
            job_id=self.job_id,
            column=self.column,
            margin=self.margin,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_profile_item(code: str, title: str) -> DefaultProfileItem:
    """Starts a default profile item in status draft."""
    return DefaultProfileItem(
        code=code,
        title=title,
        tags=[],
        updated_at=0,
        minimum=0.0,
        floor_value=0.0,
        job_id="",
        column="",
        margin=0.0,
        contact_email="",
        status=DefaultProfileItemStatus.DRAFT,
    )


class DefaultProfileItemRule(Protocol):
    """A rule a default profile item must pass. Check returns its problems, or none."""

    def check(self, item: DefaultProfileItem) -> list[str]: ...


@dataclass
class DefaultProfileItemRequiredTitleRule:
    message: str

    def check(self, item: DefaultProfileItem) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultProfileItemTitleLengthRule:
    max_length: int

    def check(self, item: DefaultProfileItem) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultProfileItemJobIdLengthRule:
    max_length: int

    def check(self, item: DefaultProfileItem) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultProfileItemValidator:
    """Runs every rule of a default profile item."""

    rules: list[DefaultProfileItemRule]

    def validate(self, item: DefaultProfileItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultProfileItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultProfileItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_profile_item_validator() -> DefaultProfileItemValidator:
    return DefaultProfileItemValidator(
        rules=[DefaultProfileItemRequiredTitleRule(message="default profile item needs an entry"), DefaultProfileItemTitleLengthRule(max_length=16), DefaultProfileItemJobIdLengthRule(max_length=64)],
    )


class DefaultProfileItemStore(Protocol):
    """Keeps default profile items by code."""

    def find(self, code: str) -> DefaultProfileItem | None: ...

    def save(self, item: DefaultProfileItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultProfileItem]: ...


@dataclass
class MemoryDefaultProfileItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultProfileItem]
    order: list[str]

    def find(self, code: str) -> DefaultProfileItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultProfileItem) -> None:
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

    def list(self) -> list[DefaultProfileItem]:
        out: list[DefaultProfileItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_profile_item_store() -> DefaultProfileItemStore:
    return MemoryDefaultProfileItemStore(items={}, order=[])


@dataclass
class CachedDefaultProfileItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultProfileItemStore
    entries: dict[str, DefaultProfileItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultProfileItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultProfileItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultProfileItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultProfileItem]:
        return self.inner.list()


def new_cached_default_profile_item_store(
    inner: MemoryDefaultProfileItemStore,
    ttl: int,
    clock: Clock,
) -> DefaultProfileItemStore:
    return CachedDefaultProfileItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultProfileItemQuery:
    """Selects default profile items. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultProfileItem) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultProfileItem]) -> list[DefaultProfileItem]:
        matched: list[DefaultProfileItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_profile_items(
    store: DefaultProfileItemStore,
    query: DefaultProfileItemQuery,
) -> list[DefaultProfileItem]:
    return query.apply(store.list())


class DefaultProfileItemAdjuster(Protocol):
    """One step of the default profile item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultProfileItem, value: float) -> float: ...


@dataclass
class MinimumDefaultProfileItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultProfileItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultProfileItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultProfileItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultProfileItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultProfileItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultProfileItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultProfileItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleDefaultProfileItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultProfileItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultProfileItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultProfileItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultProfileItemEngine:
    """Runs the default profile item steps in order and keeps a trace of each."""

    steps: list[DefaultProfileItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultProfileItem) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultProfileItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_profile_item_engine(flags: Registry) -> DefaultProfileItemEngine:
    return DefaultProfileItemEngine(
        steps=[MinimumDefaultProfileItemAdjuster(minimum=49.4), FlaggedDefaultProfileItemAdjuster(flags=flags, flag="default-profile-item-seasonal", percent=8.3), RoundingDefaultProfileItemAdjuster(step=5.0), TieredDefaultProfileItemAdjuster(bounds=[1951.0, 3988.0, 6608.0, 8054.0], rates=[0.89, 0.85, 1.1, 1.08]), TitleDefaultProfileItemAdjuster(factors={"north": 0.9, "south": 1.18, "west": 1.04}), PercentDefaultProfileItemAdjuster(percent=-7.4)],
        trace=[],
        floor=1.9,
        ceiling=15537.7,
    )


@dataclass
class DefaultProfileItemView:
    """How screens and exports show a default profile item."""

    code_text: str
    title: str
    updated_at_text: str
    minimum: str
    floor_value: str
    job_id_text: str
    column: str
    margin: str
    contact_email: str
    status_label: str


def to_default_profile_item_view(item: DefaultProfileItem) -> DefaultProfileItemView:
    return DefaultProfileItemView(
        code_text=item.code,
        title=truncate(item.title, 120),
        updated_at_text=str(item.updated_at),
        minimum=format(item.minimum, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        job_id_text=item.job_id,
        column=item.column,
        margin=format(item.margin, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_default_profile_item_views(items: list[DefaultProfileItem]) -> list[DefaultProfileItemView]:
    views: list[DefaultProfileItemView] = []
    for item in items:
        views.append(to_default_profile_item_view(item))
    return views


def sum_default_profile_item_view(view: DefaultProfileItemView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_minimum = float(view.minimum)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_updated_at) + parsed_minimum + parsed_floor_value


@dataclass
class DefaultProfileItemReport:
    """Totals of default profile items by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_profile_item_report(
    title: str,
    items: list[DefaultProfileItem],
    clock: Clock,
) -> DefaultProfileItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultProfileItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_profile_item_code(code: str) -> str:
    """Puts a default profile item code in its canonical DPI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DPI-"):
        return clean
    return f"DPI-{clean.replace(' ', '-')}"


def default_profile_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
