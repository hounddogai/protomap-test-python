"""Regional profile overrides: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalProfileOverrideStatus(StrEnum):
    """Where a regional profile override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalProfileOverride:
    """A regional profile override. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    margin: float
    window_days: int
    amount: float
    segment: str
    version: int
    weight: float
    status: RegionalProfileOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalProfileOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalProfileOverrideStatus) -> bool:
        match self.status:
            case RegionalProfileOverrideStatus.IDLE:
                return next_ == RegionalProfileOverrideStatus.WARMING or next_ == RegionalProfileOverrideStatus.DRAINING
            case RegionalProfileOverrideStatus.WARMING:
                match next_:
                    case RegionalProfileOverrideStatus.READY:
                        return True
                return False
            case RegionalProfileOverrideStatus.READY:
                match next_:
                    case RegionalProfileOverrideStatus.STOPPED:
                        return True
                return False
            case RegionalProfileOverrideStatus.DRAINING:
                return next_ == RegionalProfileOverrideStatus.STOPPED
        return False

    def move_to(self, next_: RegionalProfileOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional profile override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(self.amount + float(self.version), 2)

    def copy(self) -> RegionalProfileOverride:
        return RegionalProfileOverride(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            margin=self.margin,
            window_days=self.window_days,
            amount=self.amount,
            segment=self.segment,
            version=self.version,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_profile_override(code: str, title: str) -> RegionalProfileOverride:
    """Starts a regional profile override in status idle."""
    return RegionalProfileOverride(
        code=code,
        title=title,
        maximum=0.0,
        margin=0.0,
        window_days=0,
        amount=0.0,
        segment="",
        version=0,
        weight=0.0,
        status=RegionalProfileOverrideStatus.IDLE,
    )


class RegionalProfileOverrideStore(Protocol):
    """Keeps regional profile overrides by code."""

    def find(self, code: str) -> RegionalProfileOverride | None: ...

    def save(self, item: RegionalProfileOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalProfileOverride]: ...


@dataclass
class MemoryRegionalProfileOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalProfileOverride]
    order: list[str]

    def find(self, code: str) -> RegionalProfileOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalProfileOverride) -> None:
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

    def list(self) -> list[RegionalProfileOverride]:
        out: list[RegionalProfileOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_profile_override_store() -> RegionalProfileOverrideStore:
    return MemoryRegionalProfileOverrideStore(items={}, order=[])


@dataclass
class CachedRegionalProfileOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalProfileOverrideStore
    entries: dict[str, RegionalProfileOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalProfileOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalProfileOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalProfileOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalProfileOverride]:
        return self.inner.list()


def new_cached_regional_profile_override_store(
    inner: MemoryRegionalProfileOverrideStore,
    ttl: int,
    clock: Clock,
) -> RegionalProfileOverrideStore:
    return CachedRegionalProfileOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalProfileOverrideQuery:
    """Selects regional profile overrides. Empty fields match all."""

    segment: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalProfileOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalProfileOverride]) -> list[RegionalProfileOverride]:
        matched: list[RegionalProfileOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_profile_overrides(
    store: RegionalProfileOverrideStore,
    query: RegionalProfileOverrideQuery,
) -> list[RegionalProfileOverride]:
    return query.apply(store.list())


@dataclass
class RegionalProfileOverrideView:
    """How screens and exports show a regional profile override."""

    code: str
    title_text: str
    maximum: str
    margin_text: str
    window_days: str
    amount_text: str
    segment: str
    version: str
    weight_text: str
    status_label: str


def to_regional_profile_override_view(item: RegionalProfileOverride) -> RegionalProfileOverrideView:
    return RegionalProfileOverrideView(
        code=item.code,
        title_text=item.title,
        maximum=format(item.maximum, ".2f"),
        margin_text=format(item.margin, ".2f"),
        window_days=str(item.window_days),
        amount_text=format(item.amount, ".2f"),
        segment=item.segment,
        version=str(item.version),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_profile_override_views(items: list[RegionalProfileOverride]) -> list[RegionalProfileOverrideView]:
    views: list[RegionalProfileOverrideView] = []
    for item in items:
        views.append(to_regional_profile_override_view(item))
    return views


def sum_regional_profile_override_view(view: RegionalProfileOverrideView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_margin = float(view.margin_text)
    parsed_window_days = int(view.window_days)
    return parsed_maximum + parsed_margin + float(parsed_window_days)


@dataclass
class RegionalProfileOverrideReport:
    """Totals of regional profile overrides by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_regional_profile_override_report(
    title: str,
    items: list[RegionalProfileOverride],
    clock: Clock,
) -> RegionalProfileOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalProfileOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_profile_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_regional_profile_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
