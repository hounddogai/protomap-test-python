"""Warehouse credit baselines: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditBaselineStatus(StrEnum):
    """Where a warehouse credit baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WarehouseCreditBaseline:
    """A warehouse credit baseline. Its code is unique within a tenant."""

    code: str
    label: str
    owner_team: str
    budget: float
    starts_at: int
    job_id: str
    discount: float
    status: WarehouseCreditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditBaselineStatus) -> bool:
        match self.status:
            case WarehouseCreditBaselineStatus.OPEN:
                return next_ == WarehouseCreditBaselineStatus.ARCHIVED
            case WarehouseCreditBaselineStatus.IN_REVIEW:
                match next_:
                    case WarehouseCreditBaselineStatus.ARCHIVED:
                        return True
                return False
            case WarehouseCreditBaselineStatus.RESOLVED:
                return next_ == WarehouseCreditBaselineStatus.REOPENED
            case WarehouseCreditBaselineStatus.REOPENED:
                match next_:
                    case WarehouseCreditBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'warehouse credit baseline'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) + self.budget, 2)

    def copy(self) -> WarehouseCreditBaseline:
        return WarehouseCreditBaseline(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            budget=self.budget,
            starts_at=self.starts_at,
            job_id=self.job_id,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_warehouse_credit_baseline(code: str, label: str) -> WarehouseCreditBaseline:
    """Starts a warehouse credit baseline in status open."""
    return WarehouseCreditBaseline(
        code=code,
        label=label,
        owner_team="",
        budget=0.0,
        starts_at=0,
        job_id="",
        discount=0.0,
        status=WarehouseCreditBaselineStatus.OPEN,
    )


class WarehouseCreditBaselineStore(Protocol):
    """Keeps warehouse credit baselines by code."""

    def find(self, code: str) -> WarehouseCreditBaseline | None: ...

    def save(self, item: WarehouseCreditBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditBaseline]: ...


@dataclass
class MemoryWarehouseCreditBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditBaseline]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditBaseline) -> None:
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

    def list(self) -> list[WarehouseCreditBaseline]:
        out: list[WarehouseCreditBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_baseline_store() -> WarehouseCreditBaselineStore:
    return MemoryWarehouseCreditBaselineStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditBaselineStore
    entries: dict[str, WarehouseCreditBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditBaseline]:
        return self.inner.list()


def new_cached_warehouse_credit_baseline_store(
    inner: MemoryWarehouseCreditBaselineStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditBaselineStore:
    return CachedWarehouseCreditBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditBaselineQuery:
    """Selects warehouse credit baselines. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditBaseline) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditBaseline]) -> list[WarehouseCreditBaseline]:
        matched: list[WarehouseCreditBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_baselines(
    store: WarehouseCreditBaselineStore,
    query: WarehouseCreditBaselineQuery,
) -> list[WarehouseCreditBaseline]:
    return query.apply(store.list())


class WarehouseCreditBaselineFactor(Protocol):
    """One step of the warehouse credit baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditBaseline, value: float) -> float: ...


@dataclass
class RoundingWarehouseCreditBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWarehouseCreditBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WarehouseCreditBaselineDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: WarehouseCreditBaseline, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class WarehouseCreditBaselineEngine:
    """Runs the warehouse credit baseline steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditBaseline) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_baseline_engine() -> WarehouseCreditBaselineEngine:
    return WarehouseCreditBaselineEngine(
        steps=[RoundingWarehouseCreditBaselineAdjuster(step=0.5), PercentWarehouseCreditBaselineAdjuster(percent=-1.3), TieredWarehouseCreditBaselineAdjuster(bounds=[1006.0, 2201.0, 4403.0, 9917.0], rates=[0.83, 1.09, 0.82, 0.8]), WarehouseCreditBaselineDiscountOffsetAdjuster(weight=0.75)],
        trace=[],
        floor=4.4,
        ceiling=26745.8,
    )


@dataclass
class WarehouseCreditBaselineView:
    """How screens and exports show a warehouse credit baseline."""

    code: str
    label_text: str
    owner_team: str
    budget: str
    starts_at_text: str
    job_id_text: str
    discount: str
    status_label: str


def to_warehouse_credit_baseline_view(item: WarehouseCreditBaseline) -> WarehouseCreditBaselineView:
    return WarehouseCreditBaselineView(
        code=item.code,
        label_text=item.label,
        owner_team=truncate(item.owner_team, 40),
        budget=format(item.budget, ".2f"),
        starts_at_text=str(item.starts_at),
        job_id_text=item.job_id,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_baseline_views(items: list[WarehouseCreditBaseline]) -> list[WarehouseCreditBaselineView]:
    views: list[WarehouseCreditBaselineView] = []
    for item in items:
        views.append(to_warehouse_credit_baseline_view(item))
    return views


def sum_warehouse_credit_baseline_view(view: WarehouseCreditBaselineView) -> float:
    parsed_budget = float(view.budget)
    parsed_starts_at = int(view.starts_at_text)
    parsed_discount = float(view.discount)
    return parsed_budget + float(parsed_starts_at) + parsed_discount


@dataclass
class WarehouseCreditBaselineReport:
    """Totals of warehouse credit baselines by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_warehouse_credit_baseline_report(
    title: str,
    items: list[WarehouseCreditBaseline],
    clock: Clock,
) -> WarehouseCreditBaselineReport:
    groups: dict[str, list[WarehouseCreditBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return WarehouseCreditBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_warehouse_credit_baseline_code(code: str) -> str:
    """Puts a warehouse credit baseline code in its canonical WCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCB-"):
        return clean
    return f"WCB-{clean.replace(' ', '-')}"


def probe_warehouse_credit_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_warehouse_credit_baseline(score: float) -> str:
    """Names the band a warehouse credit baseline score falls in."""
    if score < 23.5:
        return "watch"
    if score < 26.7:
        return "medium"
    if score < 37.0:
        return "minimal"
    if score < 55.4:
        return "high"
    return "low"


def warehouse_credit_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
