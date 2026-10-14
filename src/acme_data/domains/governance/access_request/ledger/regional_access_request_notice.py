"""Regional access request notices: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalAccessRequestNoticeStatus(StrEnum):
    """Where a regional access request notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalAccessRequestNotice:
    """A regional access request notice as the access request team keeps it."""

    code: str
    label: str
    schema_version: int
    unit: str
    summary: str
    priority: int
    pinned: bool
    owner_id: str
    freshness_hours: int
    cost: float
    status: RegionalAccessRequestNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAccessRequestNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalAccessRequestNoticeStatus) -> bool:
        match self.status:
            case RegionalAccessRequestNoticeStatus.PLANNED:
                match next_:
                    case RegionalAccessRequestNoticeStatus.SCHEDULED | RegionalAccessRequestNoticeStatus.CANCELLED:
                        return True
                return False
            case RegionalAccessRequestNoticeStatus.SCHEDULED:
                match next_:
                    case RegionalAccessRequestNoticeStatus.IN_PROGRESS | RegionalAccessRequestNoticeStatus.COMPLETED:
                        return True
                return False
            case RegionalAccessRequestNoticeStatus.IN_PROGRESS:
                match next_:
                    case RegionalAccessRequestNoticeStatus.COMPLETED:
                        return True
                return False
            case RegionalAccessRequestNoticeStatus.COMPLETED:
                return next_ == RegionalAccessRequestNoticeStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalAccessRequestNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional access request notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) + float(self.priority), 2)

    def copy(self) -> RegionalAccessRequestNotice:
        return RegionalAccessRequestNotice(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            unit=self.unit,
            summary=self.summary,
            priority=self.priority,
            pinned=self.pinned,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_access_request_notice(code: str, label: str) -> RegionalAccessRequestNotice:
    """Starts a regional access request notice in status planned."""
    return RegionalAccessRequestNotice(
        code=code,
        label=label,
        schema_version=0,
        unit="",
        summary="",
        priority=0,
        pinned=False,
        owner_id="",
        freshness_hours=0,
        cost=0.0,
        status=RegionalAccessRequestNoticeStatus.PLANNED,
    )


class RegionalAccessRequestNoticeStore(Protocol):
    """Keeps regional access request notices by code."""

    def find(self, code: str) -> RegionalAccessRequestNotice | None: ...

    def save(self, item: RegionalAccessRequestNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAccessRequestNotice]: ...


@dataclass
class MemoryRegionalAccessRequestNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAccessRequestNotice]
    order: list[str]

    def find(self, code: str) -> RegionalAccessRequestNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAccessRequestNotice) -> None:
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

    def list(self) -> list[RegionalAccessRequestNotice]:
        out: list[RegionalAccessRequestNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_access_request_notice_store() -> RegionalAccessRequestNoticeStore:
    return MemoryRegionalAccessRequestNoticeStore(items={}, order=[])


@dataclass
class CachedRegionalAccessRequestNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAccessRequestNoticeStore
    entries: dict[str, RegionalAccessRequestNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAccessRequestNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAccessRequestNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAccessRequestNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAccessRequestNotice]:
        return self.inner.list()


def new_cached_regional_access_request_notice_store(
    inner: MemoryRegionalAccessRequestNoticeStore,
    ttl: int,
    clock: Clock,
) -> RegionalAccessRequestNoticeStore:
    return CachedRegionalAccessRequestNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAccessRequestNoticeQuery:
    """Selects regional access request notices. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAccessRequestNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAccessRequestNotice]) -> list[RegionalAccessRequestNotice]:
        matched: list[RegionalAccessRequestNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_access_request_notices(
    store: RegionalAccessRequestNoticeStore,
    query: RegionalAccessRequestNoticeQuery,
) -> list[RegionalAccessRequestNotice]:
    return query.apply(store.list())


class RegionalAccessRequestNoticeModifier(Protocol):
    """One step of the regional access request notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAccessRequestNotice, value: float) -> float: ...


@dataclass
class MinimumRegionalAccessRequestNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalAccessRequestNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalAccessRequestNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalAccessRequestNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalAccessRequestNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalAccessRequestNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalAccessRequestNoticeEngine:
    """Runs the regional access request notice steps in order and keeps a trace of each."""

    steps: list[RegionalAccessRequestNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalAccessRequestNotice) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[RegionalAccessRequestNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_access_request_notice_engine(flags: Registry) -> RegionalAccessRequestNoticeEngine:
    return RegionalAccessRequestNoticeEngine(
        steps=[MinimumRegionalAccessRequestNoticeAdjuster(minimum=38.7), PercentRegionalAccessRequestNoticeAdjuster(percent=14.9), FlaggedRegionalAccessRequestNoticeAdjuster(flags=flags, flag="regional-access-request-notice-batched", percent=-0.0)],
        trace=[],
        floor=1.4,
        ceiling=80687.9,
    )


@dataclass
class RegionalAccessRequestNoticeView:
    """How screens and exports show a regional access request notice."""

    code_text: str
    label: str
    schema_version: str
    unit: str
    summary: str
    priority: str
    pinned: str
    owner_id_text: str
    freshness_hours: str
    cost: str
    status_label: str


def to_regional_access_request_notice_view(item: RegionalAccessRequestNotice) -> RegionalAccessRequestNoticeView:
    return RegionalAccessRequestNoticeView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 120),
        schema_version=str(item.schema_version),
        unit=item.unit,
        summary=truncate(item.summary, 64),
        priority=str(item.priority),
        pinned=f"{item.pinned}",
        owner_id_text=truncate(item.owner_id, 40),
        freshness_hours=str(item.freshness_hours),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_access_request_notice_views(
    items: list[RegionalAccessRequestNotice],
) -> list[RegionalAccessRequestNoticeView]:
    views: list[RegionalAccessRequestNoticeView] = []
    for item in items:
        views.append(to_regional_access_request_notice_view(item))
    return views


def sum_regional_access_request_notice_view(view: RegionalAccessRequestNoticeView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_priority = int(view.priority)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_schema_version) + float(parsed_priority) + float(parsed_freshness_hours)


@dataclass
class RegionalAccessRequestNoticeReport:
    """Totals of regional access request notices by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_regional_access_request_notice_report(
    title: str,
    items: list[RegionalAccessRequestNotice],
    clock: Clock,
) -> RegionalAccessRequestNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalAccessRequestNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_access_request_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_access_request_notice(score: float) -> str:
    """Names the band a regional access request notice score falls in."""
    if score < 5.7:
        return "elevated"
    if score < 11.6:
        return "critical"
    if score < 16.7:
        return "low"
    if score < 20.5:
        return "minimal"
    return "ok"
