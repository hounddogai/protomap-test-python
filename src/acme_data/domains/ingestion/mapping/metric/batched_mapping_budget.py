"""Batched mapping budgets: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedMappingBudgetStatus(StrEnum):
    """Where a batched mapping budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedMappingBudget:
    """One batched mapping budget, with what the planners need to act on it."""

    code: str
    name: str
    timezone: str
    sample_rate: float
    window_days: int
    status: BatchedMappingBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMappingBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedMappingBudgetStatus) -> bool:
        match self.status:
            case BatchedMappingBudgetStatus.CREATED:
                match next_:
                    case BatchedMappingBudgetStatus.RETIRED:
                        return True
                return False
            case BatchedMappingBudgetStatus.VALIDATED:
                return next_ == BatchedMappingBudgetStatus.PUBLISHED
            case BatchedMappingBudgetStatus.PUBLISHED:
                return next_ == BatchedMappingBudgetStatus.RETIRED
        return False

    def move_to(self, next_: BatchedMappingBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched mapping budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) * self.sample_rate, 2)

    def copy(self) -> BatchedMappingBudget:
        return BatchedMappingBudget(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_mapping_budget(code: str, name: str) -> BatchedMappingBudget:
    """Starts a batched mapping budget in status created."""
    return BatchedMappingBudget(
        code=code,
        name=name,
        timezone="",
        sample_rate=0.0,
        window_days=0,
        status=BatchedMappingBudgetStatus.CREATED,
    )


class BatchedMappingBudgetStore(Protocol):
    """Keeps batched mapping budgets by code."""

    def find(self, code: str) -> BatchedMappingBudget | None: ...

    def save(self, item: BatchedMappingBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMappingBudget]: ...


@dataclass
class MemoryBatchedMappingBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMappingBudget]
    order: list[str]

    def find(self, code: str) -> BatchedMappingBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMappingBudget) -> None:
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

    def list(self) -> list[BatchedMappingBudget]:
        out: list[BatchedMappingBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_mapping_budget_store() -> BatchedMappingBudgetStore:
    return MemoryBatchedMappingBudgetStore(items={}, order=[])


@dataclass
class CachedBatchedMappingBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMappingBudgetStore
    entries: dict[str, BatchedMappingBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMappingBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMappingBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMappingBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMappingBudget]:
        return self.inner.list()


def new_cached_batched_mapping_budget_store(
    inner: MemoryBatchedMappingBudgetStore,
    ttl: int,
    clock: Clock,
) -> BatchedMappingBudgetStore:
    return CachedBatchedMappingBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMappingBudgetQuery:
    """Selects batched mapping budgets. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMappingBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMappingBudget]) -> list[BatchedMappingBudget]:
        matched: list[BatchedMappingBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_mapping_budgets(
    store: BatchedMappingBudgetStore,
    query: BatchedMappingBudgetQuery,
) -> list[BatchedMappingBudget]:
    return query.apply(store.list())


class BatchedMappingBudgetModifier(Protocol):
    """One step of the batched mapping budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMappingBudget, value: float) -> float: ...


@dataclass
class FlaggedBatchedMappingBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedMappingBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedMappingBudgetSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: BatchedMappingBudget, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredBatchedMappingBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMappingBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameBatchedMappingBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedMappingBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedMappingBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMappingBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedMappingBudgetEngine:
    """Runs the batched mapping budget steps in order and keeps a trace of each."""

    steps: list[BatchedMappingBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedMappingBudget) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[BatchedMappingBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_mapping_budget_engine(flags: Registry) -> BatchedMappingBudgetEngine:
    return BatchedMappingBudgetEngine(
        steps=[FlaggedBatchedMappingBudgetAdjuster(flags=flags, flag="batched-mapping-budget-batched", percent=-3.3), BatchedMappingBudgetSampleRateOffsetAdjuster(weight=1.07), TieredBatchedMappingBudgetAdjuster(bounds=[4647.0, 7236.0, 7554.0], rates=[0.92, 0.82, 0.84]), NameBatchedMappingBudgetAdjuster(factors={"east": 0.9, "retail": 1.36, "west": 0.83}), RoundingBatchedMappingBudgetAdjuster(step=0.05)],
        trace=[],
        floor=2.9,
        ceiling=6061.8,
    )


@dataclass
class BatchedMappingBudgetView:
    """How screens and exports show a batched mapping budget."""

    code: str
    name_text: str
    timezone_text: str
    sample_rate_text: str
    window_days: str
    status_label: str


def to_batched_mapping_budget_view(item: BatchedMappingBudget) -> BatchedMappingBudgetView:
    return BatchedMappingBudgetView(
        code=truncate(item.code, 40),
        name_text=item.name,
        timezone_text=truncate(item.timezone, 80),
        sample_rate_text=format(item.sample_rate, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_batched_mapping_budget_views(items: list[BatchedMappingBudget]) -> list[BatchedMappingBudgetView]:
    views: list[BatchedMappingBudgetView] = []
    for item in items:
        views.append(to_batched_mapping_budget_view(item))
    return views


def sum_batched_mapping_budget_view(view: BatchedMappingBudgetView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_window_days = int(view.window_days)
    return parsed_sample_rate + float(parsed_window_days)


@dataclass
class BatchedMappingBudgetReport:
    """Totals of batched mapping budgets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_batched_mapping_budget_report(
    title: str,
    items: list[BatchedMappingBudget],
    clock: Clock,
) -> BatchedMappingBudgetReport:
    groups: dict[str, list[BatchedMappingBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedMappingBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return BatchedMappingBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_mapping_budget_code(code: str) -> str:
    """Puts a batched mapping budget code in its canonical BMB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BMB-"):
        return clean
    return f"BMB-{clean.replace(' ', '-')}"


def batched_mapping_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def batched_mapping_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
