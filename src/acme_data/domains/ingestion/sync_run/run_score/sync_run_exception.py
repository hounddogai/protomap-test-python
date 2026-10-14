"""Sync run exceptions: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunExceptionStatus(StrEnum):
    """Where a sync run exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunException:
    """One sync run exception, with what the planners need to act on it."""

    code: str
    title: str
    name: str
    region: str
    external_ref: str
    active: bool
    score: float
    status: SyncRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunExceptionStatus) -> bool:
        match self.status:
            case SyncRunExceptionStatus.PROPOSED:
                return next_ == SyncRunExceptionStatus.APPROVED or next_ == SyncRunExceptionStatus.REJECTED
            case SyncRunExceptionStatus.APPROVED:
                match next_:
                    case SyncRunExceptionStatus.WITHDRAWN:
                        return True
                return False
            case SyncRunExceptionStatus.REJECTED:
                return next_ == SyncRunExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'sync run exception'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> SyncRunException:
        return SyncRunException(
            code=self.code,
            title=self.title,
            name=self.name,
            region=self.region,
            external_ref=self.external_ref,
            active=self.active,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_sync_run_exception(code: str, title: str) -> SyncRunException:
    """Starts a sync run exception in status proposed."""
    return SyncRunException(
        code=code,
        title=title,
        name="",
        region="",
        external_ref="",
        active=False,
        score=0.0,
        status=SyncRunExceptionStatus.PROPOSED,
    )


class SyncRunExceptionStore(Protocol):
    """Keeps sync run exceptions by code."""

    def find(self, code: str) -> SyncRunException | None: ...

    def save(self, item: SyncRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunException]: ...


@dataclass
class MemorySyncRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunException]
    order: list[str]

    def find(self, code: str) -> SyncRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunException) -> None:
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

    def list(self) -> list[SyncRunException]:
        out: list[SyncRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_exception_store() -> SyncRunExceptionStore:
    return MemorySyncRunExceptionStore(items={}, order=[])


@dataclass
class CachedSyncRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunExceptionStore
    entries: dict[str, SyncRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunException]:
        return self.inner.list()


def new_cached_sync_run_exception_store(
    inner: MemorySyncRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> SyncRunExceptionStore:
    return CachedSyncRunExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunExceptionQuery:
    """Selects sync run exceptions. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunException) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunException]) -> list[SyncRunException]:
        matched: list[SyncRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_exceptions(store: SyncRunExceptionStore, query: SyncRunExceptionQuery) -> list[SyncRunException]:
    return query.apply(store.list())


class SyncRunExceptionModifier(Protocol):
    """One step of the sync run exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunException, value: float) -> float: ...


@dataclass
class TieredSyncRunExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSyncRunExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionSyncRunExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SyncRunException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSyncRunExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SyncRunExceptionEngine:
    """Runs the sync run exception steps in order and keeps a trace of each."""

    steps: list[SyncRunExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunException) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SyncRunException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_exception_engine() -> SyncRunExceptionEngine:
    return SyncRunExceptionEngine(
        steps=[TieredSyncRunExceptionAdjuster(bounds=[7561.0, 9489.0], rates=[1.06, 0.9]), RoundingSyncRunExceptionAdjuster(step=0.5), RegionSyncRunExceptionAdjuster(factors={"retail": 0.71, "online": 1.34}), MinimumSyncRunExceptionAdjuster(minimum=42.8)],
        trace=[],
        floor=2.2,
        ceiling=89945.3,
    )


@dataclass
class SyncRunExceptionView:
    """How screens and exports show a sync run exception."""

    code_text: str
    title: str
    name: str
    region: str
    external_ref_text: str
    active: str
    score: str
    status_label: str


def to_sync_run_exception_view(item: SyncRunException) -> SyncRunExceptionView:
    return SyncRunExceptionView(
        code_text=truncate(item.code, 40),
        title=item.title,
        name=truncate(item.name, 40),
        region=item.region,
        external_ref_text=item.external_ref,
        active=f"{item.active}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_exception_views(items: list[SyncRunException]) -> list[SyncRunExceptionView]:
    views: list[SyncRunExceptionView] = []
    for item in items:
        views.append(to_sync_run_exception_view(item))
    return views


def sum_sync_run_exception_view(view: SyncRunExceptionView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class SyncRunExceptionReport:
    """Totals of sync run exceptions by region."""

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


def build_sync_run_exception_report(
    title: str,
    items: list[SyncRunException],
    clock: Clock,
) -> SyncRunExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_sync_run_exception(score: float) -> str:
    """Names the band a sync run exception score falls in."""
    if score < 34.0:
        return "low"
    if score < 45.1:
        return "high"
    if score < 56.5:
        return "minimal"
    return "elevated"


def merge_sync_run_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def sync_run_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81291.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81291.0:
            break
        spent += amount
        accepted += 1
    return accepted
