"""Chargeback groups: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.profile.regional_chargeback_assignment import RegionalChargebackAssignment
from acme_data.domains.costops.chargeback.profile.scheduled_chargeback_estimate import (
    classify_scheduled_chargeback_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackGroupStatus(StrEnum):
    """Where a chargeback group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ChargebackGroup:
    """A chargeback group. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    null_ratio: float
    retries: int
    amount: float
    expires_at: int
    starts_at: int
    status: ChargebackGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ChargebackGroupStatus) -> bool:
        match self.status:
            case ChargebackGroupStatus.OPEN:
                match next_:
                    case ChargebackGroupStatus.IN_REVIEW | ChargebackGroupStatus.ARCHIVED:
                        return True
                return False
            case ChargebackGroupStatus.IN_REVIEW:
                return next_ == ChargebackGroupStatus.RESOLVED
            case ChargebackGroupStatus.RESOLVED:
                return next_ == ChargebackGroupStatus.REOPENED or next_ == ChargebackGroupStatus.ARCHIVED
            case ChargebackGroupStatus.REOPENED:
                return next_ == ChargebackGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: ChargebackGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(float(self.retries) - self.null_ratio, 2)

    def copy(self) -> ChargebackGroup:
        return ChargebackGroup(
            code=self.code,
            title=self.title,
            country=self.country,
            null_ratio=self.null_ratio,
            retries=self.retries,
            amount=self.amount,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_chargeback_group(code: str, title: str) -> ChargebackGroup:
    """Starts a chargeback group in status open."""
    return ChargebackGroup(
        code=code,
        title=title,
        country="",
        null_ratio=0.0,
        retries=0,
        amount=0.0,
        expires_at=0,
        starts_at=0,
        status=ChargebackGroupStatus.OPEN,
    )


class ChargebackGroupStore(Protocol):
    """Keeps chargeback groups by code."""

    def find(self, code: str) -> ChargebackGroup | None: ...

    def save(self, item: ChargebackGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackGroup]: ...


@dataclass
class MemoryChargebackGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackGroup]
    order: list[str]

    def find(self, code: str) -> ChargebackGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackGroup) -> None:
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

    def list(self) -> list[ChargebackGroup]:
        out: list[ChargebackGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_group_store() -> ChargebackGroupStore:
    return MemoryChargebackGroupStore(items={}, order=[])


@dataclass
class CachedChargebackGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackGroupStore
    entries: dict[str, ChargebackGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackGroup]:
        return self.inner.list()


def new_cached_chargeback_group_store(
    inner: MemoryChargebackGroupStore,
    ttl: int,
    clock: Clock,
) -> ChargebackGroupStore:
    return CachedChargebackGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackGroupQuery:
    """Selects chargeback groups. Empty fields match all."""

    country: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackGroup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackGroup]) -> list[ChargebackGroup]:
        matched: list[ChargebackGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_groups(store: ChargebackGroupStore, query: ChargebackGroupQuery) -> list[ChargebackGroup]:
    return query.apply(store.list())


class ChargebackGroupStep(Protocol):
    """One step of the chargeback group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackGroup, value: float) -> float: ...


@dataclass
class CapChargebackGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredChargebackGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedChargebackGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumChargebackGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryChargebackGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ChargebackGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackGroupEngine:
    """Runs the chargeback group steps in order and keeps a trace of each."""

    steps: list[ChargebackGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ChargebackGroup) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_chargeback_group_engine(flags: Registry) -> ChargebackGroupEngine:
    return ChargebackGroupEngine(
        steps=[CapChargebackGroupAdjuster(cap=45748.0), TieredChargebackGroupAdjuster(bounds=[2325.0, 7662.0, 8291.0], rates=[1.04, 0.81, 1.12]), FlaggedChargebackGroupAdjuster(flags=flags, flag="chargeback-group-fallback", percent=-9.2), MinimumChargebackGroupAdjuster(minimum=27.0), CountryChargebackGroupAdjuster(factors={"central": 1.22, "west": 0.87, "online": 1.08})],
        trace=[],
        floor=1.9,
        ceiling=4348.5,
    )


@dataclass
class ChargebackGroupView:
    """How screens and exports show a chargeback group."""

    code: str
    title_text: str
    country: str
    null_ratio: str
    retries: str
    amount: str
    expires_at: str
    starts_at: str
    status_label: str


def to_chargeback_group_view(item: ChargebackGroup) -> ChargebackGroupView:
    return ChargebackGroupView(
        code=item.code,
        title_text=truncate(item.title, 80),
        country=item.country,
        null_ratio=format(item.null_ratio, ".2f"),
        retries=str(item.retries),
        amount=format(item.amount, ".2f"),
        expires_at=str(item.expires_at),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_group_views(items: list[ChargebackGroup]) -> list[ChargebackGroupView]:
    views: list[ChargebackGroupView] = []
    for item in items:
        views.append(to_chargeback_group_view(item))
    return views


def sum_chargeback_group_view(view: ChargebackGroupView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_retries = int(view.retries)
    parsed_amount = float(view.amount)
    return parsed_null_ratio + float(parsed_retries) + parsed_amount


@dataclass
class ChargebackGroupReport:
    """Totals of chargeback groups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_chargeback_group_report(title: str, items: list[ChargebackGroup], clock: Clock) -> ChargebackGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_chargeback_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_chargeback_group_code(code: str) -> str:
    """Puts a chargeback group code in its canonical CG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CG-"):
        return clean
    return f"CG-{clean.replace(' ', '-')}"


def summarize_regional_chargeback_assignments_for_group(
    items: list[RegionalChargebackAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_chargeback_groups_from_assignment(items: list[RegionalChargebackAssignment]) -> list[ChargebackGroup]:
    out: list[ChargebackGroup] = []
    for item in items:
        derived = new_chargeback_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_chargeback_group(item: ChargebackGroup) -> str:
    return classify_scheduled_chargeback_estimate(item.effective_value())
