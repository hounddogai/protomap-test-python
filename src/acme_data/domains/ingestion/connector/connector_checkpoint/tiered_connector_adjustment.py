"""Tiered connector adjustments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredConnectorAdjustmentStatus(StrEnum):
    """Where a tiered connector adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredConnectorAdjustment:
    """A tiered connector adjustment as the connector team keeps it."""

    code: str
    title: str
    watermark: int
    owner_id: str
    window_days: int
    active: bool
    ratio: float
    version: int
    expires_at: int
    sample_rate: float
    capacity: int
    status: TieredConnectorAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConnectorAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredConnectorAdjustmentStatus) -> bool:
        match self.status:
            case TieredConnectorAdjustmentStatus.PLANNED:
                return next_ == TieredConnectorAdjustmentStatus.SCHEDULED or next_ == TieredConnectorAdjustmentStatus.IN_PROGRESS
            case TieredConnectorAdjustmentStatus.SCHEDULED:
                match next_:
                    case TieredConnectorAdjustmentStatus.IN_PROGRESS:
                        return True
                return False
            case TieredConnectorAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case TieredConnectorAdjustmentStatus.COMPLETED:
                        return True
                return False
            case TieredConnectorAdjustmentStatus.COMPLETED:
                return next_ == TieredConnectorAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: TieredConnectorAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered connector adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'tiered connector adjustment'} {self.code}"

    def net_load(self) -> float:
        return round(self.ratio + float(self.window_days), 2)

    def copy(self) -> TieredConnectorAdjustment:
        return TieredConnectorAdjustment(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            owner_id=self.owner_id,
            window_days=self.window_days,
            active=self.active,
            ratio=self.ratio,
            version=self.version,
            expires_at=self.expires_at,
            sample_rate=self.sample_rate,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_connector_adjustment(code: str, title: str) -> TieredConnectorAdjustment:
    """Starts a tiered connector adjustment in status planned."""
    return TieredConnectorAdjustment(
        code=code,
        title=title,
        watermark=0,
        owner_id="",
        window_days=0,
        active=False,
        ratio=0.0,
        version=0,
        expires_at=0,
        sample_rate=0.0,
        capacity=0,
        status=TieredConnectorAdjustmentStatus.PLANNED,
    )


class TieredConnectorAdjustmentRule(Protocol):
    """A rule a tiered connector adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredConnectorAdjustment) -> list[str]: ...


@dataclass
class TieredConnectorAdjustmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredConnectorAdjustment) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredConnectorAdjustmentActiveGuardRule:
    limit: int

    def check(self, item: TieredConnectorAdjustment) -> list[str]:
        if item.active and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while active"]
        return []


@dataclass
class TieredConnectorAdjustmentAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: TieredConnectorAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is missing"]
        return []


@dataclass
class TieredConnectorAdjustmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: TieredConnectorAdjustment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorAdjustmentValidator:
    """Runs every rule of a tiered connector adjustment."""

    rules: list[TieredConnectorAdjustmentRule]

    def validate(self, item: TieredConnectorAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredConnectorAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConnectorAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_connector_adjustment_validator() -> TieredConnectorAdjustmentValidator:
    return TieredConnectorAdjustmentValidator(
        rules=[TieredConnectorAdjustmentRatioRangeRule(min=9.4, max=4910.5), TieredConnectorAdjustmentActiveGuardRule(limit=3600), TieredConnectorAdjustmentAllowedOwnerIdRule(allowed=[]), TieredConnectorAdjustmentOwnerIdLengthRule(max_length=86400)],
    )


class TieredConnectorAdjustmentStore(Protocol):
    """Keeps tiered connector adjustments by code."""

    def find(self, code: str) -> TieredConnectorAdjustment | None: ...

    def save(self, item: TieredConnectorAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConnectorAdjustment]: ...


@dataclass
class MemoryTieredConnectorAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConnectorAdjustment]
    order: list[str]

    def find(self, code: str) -> TieredConnectorAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConnectorAdjustment) -> None:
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

    def list(self) -> list[TieredConnectorAdjustment]:
        out: list[TieredConnectorAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_connector_adjustment_store() -> TieredConnectorAdjustmentStore:
    return MemoryTieredConnectorAdjustmentStore(items={}, order=[])


@dataclass
class CachedTieredConnectorAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConnectorAdjustmentStore
    entries: dict[str, TieredConnectorAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConnectorAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConnectorAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConnectorAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConnectorAdjustment]:
        return self.inner.list()


def new_cached_tiered_connector_adjustment_store(
    inner: MemoryTieredConnectorAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TieredConnectorAdjustmentStore:
    return CachedTieredConnectorAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConnectorAdjustmentQuery:
    """Selects tiered connector adjustments. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConnectorAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConnectorAdjustment]) -> list[TieredConnectorAdjustment]:
        matched: list[TieredConnectorAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_connector_adjustments(
    store: TieredConnectorAdjustmentStore,
    query: TieredConnectorAdjustmentQuery,
) -> list[TieredConnectorAdjustment]:
    return query.apply(store.list())


@dataclass
class TieredConnectorAdjustmentView:
    """How screens and exports show a tiered connector adjustment."""

    code_text: str
    title_text: str
    watermark: str
    owner_id: str
    window_days_text: str
    active: str
    ratio: str
    version: str
    expires_at_text: str
    sample_rate: str
    capacity_text: str
    status_label: str


def to_tiered_connector_adjustment_view(item: TieredConnectorAdjustment) -> TieredConnectorAdjustmentView:
    return TieredConnectorAdjustmentView(
        code_text=item.code,
        title_text=item.title,
        watermark=str(item.watermark),
        owner_id=item.owner_id,
        window_days_text=str(item.window_days),
        active=f"{item.active}",
        ratio=format(item.ratio, ".2f"),
        version=str(item.version),
        expires_at_text=str(item.expires_at),
        sample_rate=format(item.sample_rate, ".2f"),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_connector_adjustment_views(
    items: list[TieredConnectorAdjustment],
) -> list[TieredConnectorAdjustmentView]:
    views: list[TieredConnectorAdjustmentView] = []
    for item in items:
        views.append(to_tiered_connector_adjustment_view(item))
    return views


def sum_tiered_connector_adjustment_view(view: TieredConnectorAdjustmentView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_window_days = int(view.window_days_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_watermark) + float(parsed_window_days) + parsed_ratio


@dataclass
class TieredConnectorAdjustmentReport:
    """Totals of tiered connector adjustments by title."""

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


def build_tiered_connector_adjustment_report(
    title: str,
    items: list[TieredConnectorAdjustment],
    clock: Clock,
) -> TieredConnectorAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredConnectorAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_connector_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_connector_adjustment(score: float) -> str:
    """Names the band a tiered connector adjustment score falls in."""
    if score < 43.3:
        return "ok"
    if score < 72.9:
        return "elevated"
    if score < 78.7:
        return "high"
    if score < 90.7:
        return "minimal"
    return "watch"


def normalize_tiered_connector_adjustment_code(code: str) -> str:
    """Puts a tiered connector adjustment code in its canonical TCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCA-"):
        return clean
    return f"TCA-{clean.replace(' ', '-')}"


def merge_tiered_connector_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
