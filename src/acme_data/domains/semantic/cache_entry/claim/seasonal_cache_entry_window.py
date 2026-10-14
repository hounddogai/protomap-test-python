"""Seasonal cache entry windows: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.override_item.join_path_forecast import join_path_forecast_weight
from acme_data.domains.semantic.join_path.override_item.join_path_manifest import JoinPathManifest
from acme_data.domains.semantic.query_plan.plan_digest.batched_query_plan_metric import BatchedQueryPlanMetric
from acme_data.domains.semantic.query_plan.plan_digest.lenient_query_plan_digest import (
    lenient_query_plan_digest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalCacheEntryWindowStatus(StrEnum):
    """Where a seasonal cache entry window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalCacheEntryWindow:
    """One seasonal cache entry window, with what the planners need to act on it."""

    code: str
    name: str
    watermark: int
    grace_days: int
    null_ratio: float
    row_count: int
    region: str
    status: SeasonalCacheEntryWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCacheEntryWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCacheEntryWindowStatus) -> bool:
        match self.status:
            case SeasonalCacheEntryWindowStatus.IDLE:
                return next_ == SeasonalCacheEntryWindowStatus.WARMING or next_ == SeasonalCacheEntryWindowStatus.DRAINING
            case SeasonalCacheEntryWindowStatus.WARMING:
                return next_ == SeasonalCacheEntryWindowStatus.READY or next_ == SeasonalCacheEntryWindowStatus.STOPPED
            case SeasonalCacheEntryWindowStatus.READY:
                match next_:
                    case SeasonalCacheEntryWindowStatus.STOPPED:
                        return True
                return False
            case SeasonalCacheEntryWindowStatus.DRAINING:
                return next_ == SeasonalCacheEntryWindowStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalCacheEntryWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cache entry window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_total(self) -> float:
        return round(float(self.grace_days) + float(self.row_count), 2)

    def copy(self) -> SeasonalCacheEntryWindow:
        return SeasonalCacheEntryWindow(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            grace_days=self.grace_days,
            null_ratio=self.null_ratio,
            row_count=self.row_count,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_cache_entry_window(code: str, name: str) -> SeasonalCacheEntryWindow:
    """Starts a seasonal cache entry window in status idle."""
    return SeasonalCacheEntryWindow(
        code=code,
        name=name,
        watermark=0,
        grace_days=0,
        null_ratio=0.0,
        row_count=0,
        region="",
        status=SeasonalCacheEntryWindowStatus.IDLE,
    )


class SeasonalCacheEntryWindowRule(Protocol):
    """A rule a seasonal cache entry window must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCacheEntryWindow) -> list[str]: ...


@dataclass
class SeasonalCacheEntryWindowRequiredNameRule:
    message: str

    def check(self, item: SeasonalCacheEntryWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryWindowRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalCacheEntryWindow) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalCacheEntryWindowNameLengthRule:
    max_length: int

    def check(self, item: SeasonalCacheEntryWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCacheEntryWindowRequiredRegionRule:
    message: str

    def check(self, item: SeasonalCacheEntryWindow) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalCacheEntryWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class SeasonalCacheEntryWindowRegionLengthRule:
    max_length: int

    def check(self, item: SeasonalCacheEntryWindow) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCacheEntryWindowValidator:
    """Runs every rule of a seasonal cache entry window."""

    rules: list[SeasonalCacheEntryWindowRule]

    def validate(self, item: SeasonalCacheEntryWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalCacheEntryWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCacheEntryWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cache_entry_window_validator() -> SeasonalCacheEntryWindowValidator:
    return SeasonalCacheEntryWindowValidator(
        rules=[SeasonalCacheEntryWindowRequiredNameRule(message="seasonal cache entry window needs this field"), SeasonalCacheEntryWindowRowCountRangeRule(min=120, max=120), SeasonalCacheEntryWindowNameLengthRule(max_length=16), SeasonalCacheEntryWindowRequiredRegionRule(message="seasonal cache entry window needs a value"), SeasonalCacheEntryWindowAllowedNameRule(allowed=["tiered", "pending", "legacy"]), SeasonalCacheEntryWindowRegionLengthRule(max_length=3600)],
    )


class SeasonalCacheEntryWindowStore(Protocol):
    """Keeps seasonal cache entry windows by code."""

    def find(self, code: str) -> SeasonalCacheEntryWindow | None: ...

    def save(self, item: SeasonalCacheEntryWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCacheEntryWindow]: ...


@dataclass
class MemorySeasonalCacheEntryWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCacheEntryWindow]
    order: list[str]

    def find(self, code: str) -> SeasonalCacheEntryWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCacheEntryWindow) -> None:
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

    def list(self) -> list[SeasonalCacheEntryWindow]:
        out: list[SeasonalCacheEntryWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cache_entry_window_store() -> SeasonalCacheEntryWindowStore:
    return MemorySeasonalCacheEntryWindowStore(items={}, order=[])


@dataclass
class CachedSeasonalCacheEntryWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCacheEntryWindowStore
    entries: dict[str, SeasonalCacheEntryWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCacheEntryWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCacheEntryWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCacheEntryWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCacheEntryWindow]:
        return self.inner.list()


def new_cached_seasonal_cache_entry_window_store(
    inner: MemorySeasonalCacheEntryWindowStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCacheEntryWindowStore:
    return CachedSeasonalCacheEntryWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCacheEntryWindowQuery:
    """Selects seasonal cache entry windows. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCacheEntryWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCacheEntryWindow]) -> list[SeasonalCacheEntryWindow]:
        matched: list[SeasonalCacheEntryWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cache_entry_windows(
    store: SeasonalCacheEntryWindowStore,
    query: SeasonalCacheEntryWindowQuery,
) -> list[SeasonalCacheEntryWindow]:
    return query.apply(store.list())


@dataclass
class SeasonalCacheEntryWindowView:
    """How screens and exports show a seasonal cache entry window."""

    code: str
    name: str
    watermark: str
    grace_days: str
    null_ratio: str
    row_count: str
    region: str
    status_label: str


def to_seasonal_cache_entry_window_view(item: SeasonalCacheEntryWindow) -> SeasonalCacheEntryWindowView:
    return SeasonalCacheEntryWindowView(
        code=item.code,
        name=item.name,
        watermark=str(item.watermark),
        grace_days=str(item.grace_days),
        null_ratio=format(item.null_ratio, ".2f"),
        row_count=str(item.row_count),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cache_entry_window_views(
    items: list[SeasonalCacheEntryWindow],
) -> list[SeasonalCacheEntryWindowView]:
    views: list[SeasonalCacheEntryWindowView] = []
    for item in items:
        views.append(to_seasonal_cache_entry_window_view(item))
    return views


def sum_seasonal_cache_entry_window_view(view: SeasonalCacheEntryWindowView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_grace_days = int(view.grace_days)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_watermark) + float(parsed_grace_days) + parsed_null_ratio


@dataclass
class SeasonalCacheEntryWindowReport:
    """Totals of seasonal cache entry windows by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_seasonal_cache_entry_window_report(
    title: str,
    items: list[SeasonalCacheEntryWindow],
    clock: Clock,
) -> SeasonalCacheEntryWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalCacheEntryWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalCacheEntryWindowService:
    """Moves seasonal cache entry windows through their life cycle and keeps a journal of what it did."""

    store: SeasonalCacheEntryWindowStore
    validator: SeasonalCacheEntryWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cache entry window {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalCacheEntryWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cache entry window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalCacheEntryWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_seasonal_cache_entry_window_service(
    store: SeasonalCacheEntryWindowStore,
    clock: Clock,
) -> SeasonalCacheEntryWindowService:
    return SeasonalCacheEntryWindowService(
        store=store,
        validator=default_seasonal_cache_entry_window_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_cache_entry_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def seasonal_cache_entry_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_cache_entry_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4907.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4907.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_query_plan_metrics_for_window(items: list[BatchedQueryPlanMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_seasonal_cache_entry_windows_from_metric(
    items: list[BatchedQueryPlanMetric],
) -> list[SeasonalCacheEntryWindow]:
    out: list[SeasonalCacheEntryWindow] = []
    for item in items:
        derived = new_seasonal_cache_entry_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_seasonal_cache_entry_window(item: SeasonalCacheEntryWindow) -> str:
    return lenient_query_plan_digest_bucket(item.projected_total())


def summarize_join_path_manifests_for_window(items: list[JoinPathManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_seasonal_cache_entry_windows_from_manifest(
    items: list[JoinPathManifest],
) -> list[SeasonalCacheEntryWindow]:
    out: list[SeasonalCacheEntryWindow] = []
    for item in items:
        derived = new_seasonal_cache_entry_window(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_seasonal_cache_entry_window(item: SeasonalCacheEntryWindow) -> float:
    return join_path_forecast_weight(1, True)
