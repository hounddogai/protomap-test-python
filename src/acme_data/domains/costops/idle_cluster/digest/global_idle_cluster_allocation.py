"""Global idle cluster allocations: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalIdleClusterAllocationStatus(StrEnum):
    """Where a global idle cluster allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalIdleClusterAllocation:
    """A global idle cluster allocation as the idle cluster team keeps it."""

    code: str
    name: str
    ratio: float
    phone: str
    category: str
    description: str
    freshness_hours: int
    notes: str
    retries: int
    owner_id: str
    status: GlobalIdleClusterAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalIdleClusterAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalIdleClusterAllocationStatus) -> bool:
        match self.status:
            case GlobalIdleClusterAllocationStatus.DRAFT:
                match next_:
                    case GlobalIdleClusterAllocationStatus.ACTIVE:
                        return True
                return False
            case GlobalIdleClusterAllocationStatus.PENDING:
                match next_:
                    case GlobalIdleClusterAllocationStatus.SUSPENDED:
                        return True
                return False
            case GlobalIdleClusterAllocationStatus.ACTIVE:
                match next_:
                    case GlobalIdleClusterAllocationStatus.SUSPENDED | GlobalIdleClusterAllocationStatus.CLOSED:
                        return True
                return False
            case GlobalIdleClusterAllocationStatus.SUSPENDED:
                return next_ == GlobalIdleClusterAllocationStatus.CLOSED
        return False

    def move_to(self, next_: GlobalIdleClusterAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global idle cluster allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(self.ratio + float(self.freshness_hours), 2)

    def copy(self) -> GlobalIdleClusterAllocation:
        return GlobalIdleClusterAllocation(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            phone=self.phone,
            category=self.category,
            description=self.description,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            retries=self.retries,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_idle_cluster_allocation(code: str, name: str) -> GlobalIdleClusterAllocation:
    """Starts a global idle cluster allocation in status draft."""
    return GlobalIdleClusterAllocation(
        code=code,
        name=name,
        ratio=0.0,
        phone="",
        category="",
        description="",
        freshness_hours=0,
        notes="",
        retries=0,
        owner_id="",
        status=GlobalIdleClusterAllocationStatus.DRAFT,
    )


class GlobalIdleClusterAllocationStore(Protocol):
    """Keeps global idle cluster allocations by code."""

    def find(self, code: str) -> GlobalIdleClusterAllocation | None: ...

    def save(self, item: GlobalIdleClusterAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalIdleClusterAllocation]: ...


@dataclass
class MemoryGlobalIdleClusterAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalIdleClusterAllocation]
    order: list[str]

    def find(self, code: str) -> GlobalIdleClusterAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalIdleClusterAllocation) -> None:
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

    def list(self) -> list[GlobalIdleClusterAllocation]:
        out: list[GlobalIdleClusterAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_idle_cluster_allocation_store() -> GlobalIdleClusterAllocationStore:
    return MemoryGlobalIdleClusterAllocationStore(items={}, order=[])


@dataclass
class CachedGlobalIdleClusterAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalIdleClusterAllocationStore
    entries: dict[str, GlobalIdleClusterAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalIdleClusterAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalIdleClusterAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalIdleClusterAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalIdleClusterAllocation]:
        return self.inner.list()


def new_cached_global_idle_cluster_allocation_store(
    inner: MemoryGlobalIdleClusterAllocationStore,
    ttl: int,
    clock: Clock,
) -> GlobalIdleClusterAllocationStore:
    return CachedGlobalIdleClusterAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalIdleClusterAllocationQuery:
    """Selects global idle cluster allocations. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalIdleClusterAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalIdleClusterAllocation]) -> list[GlobalIdleClusterAllocation]:
        matched: list[GlobalIdleClusterAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_idle_cluster_allocations(
    store: GlobalIdleClusterAllocationStore,
    query: GlobalIdleClusterAllocationQuery,
) -> list[GlobalIdleClusterAllocation]:
    return query.apply(store.list())


class GlobalIdleClusterAllocationStep(Protocol):
    """One step of the global idle cluster allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalIdleClusterAllocation, value: float) -> float: ...


@dataclass
class GlobalIdleClusterAllocationFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: GlobalIdleClusterAllocation, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredGlobalIdleClusterAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalIdleClusterAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryGlobalIdleClusterAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: GlobalIdleClusterAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalIdleClusterAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalIdleClusterAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlobalIdleClusterAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalIdleClusterAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalIdleClusterAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalIdleClusterAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalIdleClusterAllocationEngine:
    """Runs the global idle cluster allocation steps in order and keeps a trace of each."""

    steps: list[GlobalIdleClusterAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalIdleClusterAllocation) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[GlobalIdleClusterAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_idle_cluster_allocation_engine() -> GlobalIdleClusterAllocationEngine:
    return GlobalIdleClusterAllocationEngine(
        steps=[GlobalIdleClusterAllocationFreshnessHoursOffsetAdjuster(weight=0.97), TieredGlobalIdleClusterAllocationAdjuster(bounds=[3348.0, 5201.0, 7064.0, 9465.0], rates=[0.95, 1.03, 1.01, 1.07]), CategoryGlobalIdleClusterAllocationAdjuster(factors={"west": 1.27, "south": 1.12}), MinimumGlobalIdleClusterAllocationAdjuster(minimum=40.0), RoundingGlobalIdleClusterAllocationAdjuster(step=1.0), PercentGlobalIdleClusterAllocationAdjuster(percent=7.0)],
        trace=[],
        floor=0.2,
        ceiling=73910.9,
    )


@dataclass
class GlobalIdleClusterAllocationView:
    """How screens and exports show a global idle cluster allocation."""

    code: str
    name: str
    ratio: str
    phone: str
    category: str
    description: str
    freshness_hours: str
    notes: str
    retries: str
    owner_id: str
    status_label: str


def to_global_idle_cluster_allocation_view(item: GlobalIdleClusterAllocation) -> GlobalIdleClusterAllocationView:
    return GlobalIdleClusterAllocationView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 64),
        ratio=format(item.ratio, ".2f"),
        phone=truncate(item.phone, 40),
        category=truncate(item.category, 120),
        description=item.description,
        freshness_hours=str(item.freshness_hours),
        notes=truncate(item.notes, 80),
        retries=str(item.retries),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_idle_cluster_allocation_views(
    items: list[GlobalIdleClusterAllocation],
) -> list[GlobalIdleClusterAllocationView]:
    views: list[GlobalIdleClusterAllocationView] = []
    for item in items:
        views.append(to_global_idle_cluster_allocation_view(item))
    return views


def sum_global_idle_cluster_allocation_view(view: GlobalIdleClusterAllocationView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_retries = int(view.retries)
    return parsed_ratio + float(parsed_freshness_hours) + float(parsed_retries)


@dataclass
class GlobalIdleClusterAllocationReport:
    """Totals of global idle cluster allocations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_global_idle_cluster_allocation_report(
    title: str,
    items: list[GlobalIdleClusterAllocation],
    clock: Clock,
) -> GlobalIdleClusterAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalIdleClusterAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_global_idle_cluster_allocation_code(code: str) -> str:
    """Puts a global idle cluster allocation code in its canonical GICA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GICA-"):
        return clean
    return f"GICA-{clean.replace(' ', '-')}"


def merge_global_idle_cluster_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_global_idle_cluster_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-idle-cluster-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_idle_cluster_allocation(score: float) -> str:
    """Names the band a global idle cluster allocation score falls in."""
    if score < 13.9:
        return "ok"
    if score < 76.1:
        return "minimal"
    if score < 79.4:
        return "critical"
    return "medium"
