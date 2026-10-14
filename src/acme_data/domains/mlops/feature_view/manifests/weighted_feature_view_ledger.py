"""Weighted feature view ledgers: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedFeatureViewLedgerStatus(StrEnum):
    """Where a weighted feature view ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedFeatureViewLedger:
    """A weighted feature view ledger. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    timezone: str
    retries: int
    sample_rate: float
    status: WeightedFeatureViewLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedFeatureViewLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedFeatureViewLedgerStatus) -> bool:
        match self.status:
            case WeightedFeatureViewLedgerStatus.PLANNED:
                match next_:
                    case WeightedFeatureViewLedgerStatus.IN_PROGRESS:
                        return True
                return False
            case WeightedFeatureViewLedgerStatus.SCHEDULED:
                return next_ == WeightedFeatureViewLedgerStatus.COMPLETED or next_ == WeightedFeatureViewLedgerStatus.CANCELLED
            case WeightedFeatureViewLedgerStatus.IN_PROGRESS:
                match next_:
                    case WeightedFeatureViewLedgerStatus.COMPLETED:
                        return True
                return False
            case WeightedFeatureViewLedgerStatus.COMPLETED:
                return next_ == WeightedFeatureViewLedgerStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedFeatureViewLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted feature view ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted feature view ledger'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.sequence) - float(self.retries), 2)

    def copy(self) -> WeightedFeatureViewLedger:
        return WeightedFeatureViewLedger(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            timezone=self.timezone,
            retries=self.retries,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_feature_view_ledger(code: str, label: str) -> WeightedFeatureViewLedger:
    """Starts a weighted feature view ledger in status planned."""
    return WeightedFeatureViewLedger(
        code=code,
        label=label,
        sequence=0,
        timezone="",
        retries=0,
        sample_rate=0.0,
        status=WeightedFeatureViewLedgerStatus.PLANNED,
    )


class WeightedFeatureViewLedgerStore(Protocol):
    """Keeps weighted feature view ledgers by code."""

    def find(self, code: str) -> WeightedFeatureViewLedger | None: ...

    def save(self, item: WeightedFeatureViewLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedFeatureViewLedger]: ...


@dataclass
class MemoryWeightedFeatureViewLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedFeatureViewLedger]
    order: list[str]

    def find(self, code: str) -> WeightedFeatureViewLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedFeatureViewLedger) -> None:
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

    def list(self) -> list[WeightedFeatureViewLedger]:
        out: list[WeightedFeatureViewLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_feature_view_ledger_store() -> WeightedFeatureViewLedgerStore:
    return MemoryWeightedFeatureViewLedgerStore(items={}, order=[])


@dataclass
class CachedWeightedFeatureViewLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedFeatureViewLedgerStore
    entries: dict[str, WeightedFeatureViewLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedFeatureViewLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedFeatureViewLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedFeatureViewLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedFeatureViewLedger]:
        return self.inner.list()


def new_cached_weighted_feature_view_ledger_store(
    inner: MemoryWeightedFeatureViewLedgerStore,
    ttl: int,
    clock: Clock,
) -> WeightedFeatureViewLedgerStore:
    return CachedWeightedFeatureViewLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedFeatureViewLedgerQuery:
    """Selects weighted feature view ledgers. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedFeatureViewLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedFeatureViewLedger]) -> list[WeightedFeatureViewLedger]:
        matched: list[WeightedFeatureViewLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_feature_view_ledgers(
    store: WeightedFeatureViewLedgerStore,
    query: WeightedFeatureViewLedgerQuery,
) -> list[WeightedFeatureViewLedger]:
    return query.apply(store.list())


@dataclass
class WeightedFeatureViewLedgerView:
    """How screens and exports show a weighted feature view ledger."""

    code: str
    label: str
    sequence: str
    timezone_text: str
    retries: str
    sample_rate: str
    status_label: str


def to_weighted_feature_view_ledger_view(item: WeightedFeatureViewLedger) -> WeightedFeatureViewLedgerView:
    return WeightedFeatureViewLedgerView(
        code=truncate(item.code, 120),
        label=item.label,
        sequence=str(item.sequence),
        timezone_text=truncate(item.timezone, 80),
        retries=str(item.retries),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_feature_view_ledger_views(
    items: list[WeightedFeatureViewLedger],
) -> list[WeightedFeatureViewLedgerView]:
    views: list[WeightedFeatureViewLedgerView] = []
    for item in items:
        views.append(to_weighted_feature_view_ledger_view(item))
    return views


def sum_weighted_feature_view_ledger_view(view: WeightedFeatureViewLedgerView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_retries = int(view.retries)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_sequence) + float(parsed_retries) + parsed_sample_rate


@dataclass
class WeightedFeatureViewLedgerReport:
    """Totals of weighted feature view ledgers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_feature_view_ledger_report(
    title: str,
    items: list[WeightedFeatureViewLedger],
    clock: Clock,
) -> WeightedFeatureViewLedgerReport:
    groups: dict[str, list[WeightedFeatureViewLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedFeatureViewLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return WeightedFeatureViewLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_feature_view_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-feature-view-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_feature_view_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def weighted_feature_view_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_feature_view_ledger_code(code: str) -> str:
    """Puts a weighted feature view ledger code in its canonical WFVL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WFVL-"):
        return clean
    return f"WFVL-{clean.replace(' ', '-')}"
