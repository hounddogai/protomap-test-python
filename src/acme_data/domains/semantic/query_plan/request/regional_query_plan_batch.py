"""Regional query plan batches: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.ledger.default_dimension_exception import DefaultDimensionException
from acme_data.domains.semantic.dimension.ledger.dimension_assignment import classify_dimension_assignment
from acme_data.domains.semantic.join_path.tier.default_join_path_rollup import DefaultJoinPathRollup
from acme_data.domains.semantic.join_path.tier.join_path_budget import classify_join_path_budget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalQueryPlanBatchStatus(StrEnum):
    """Where a regional query plan batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalQueryPlanBatch:
    """A regional query plan batch as the query plan team keeps it."""

    code: str
    title: str
    owner_team: str
    source: str
    drift: float
    freshness_hours: int
    visible: bool
    amount: float
    category: str
    channel: str
    status: RegionalQueryPlanBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQueryPlanBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalQueryPlanBatchStatus) -> bool:
        match self.status:
            case RegionalQueryPlanBatchStatus.PLANNED:
                match next_:
                    case RegionalQueryPlanBatchStatus.CANCELLED:
                        return True
                return False
            case RegionalQueryPlanBatchStatus.SCHEDULED:
                match next_:
                    case RegionalQueryPlanBatchStatus.IN_PROGRESS | RegionalQueryPlanBatchStatus.COMPLETED:
                        return True
                return False
            case RegionalQueryPlanBatchStatus.IN_PROGRESS:
                return next_ == RegionalQueryPlanBatchStatus.CANCELLED
            case RegionalQueryPlanBatchStatus.COMPLETED:
                match next_:
                    case RegionalQueryPlanBatchStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalQueryPlanBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional query plan batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional query plan batch'} {self.code}"

    def effective_value(self) -> float:
        return round(self.drift * float(self.freshness_hours), 2)

    def copy(self) -> RegionalQueryPlanBatch:
        return RegionalQueryPlanBatch(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            source=self.source,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            amount=self.amount,
            category=self.category,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_query_plan_batch(code: str, title: str) -> RegionalQueryPlanBatch:
    """Starts a regional query plan batch in status planned."""
    return RegionalQueryPlanBatch(
        code=code,
        title=title,
        owner_team="",
        source="",
        drift=0.0,
        freshness_hours=0,
        visible=False,
        amount=0.0,
        category="",
        channel="",
        status=RegionalQueryPlanBatchStatus.PLANNED,
    )


class RegionalQueryPlanBatchStore(Protocol):
    """Keeps regional query plan batches by code."""

    def find(self, code: str) -> RegionalQueryPlanBatch | None: ...

    def save(self, item: RegionalQueryPlanBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalQueryPlanBatch]: ...


@dataclass
class MemoryRegionalQueryPlanBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalQueryPlanBatch]
    order: list[str]

    def find(self, code: str) -> RegionalQueryPlanBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalQueryPlanBatch) -> None:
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

    def list(self) -> list[RegionalQueryPlanBatch]:
        out: list[RegionalQueryPlanBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_query_plan_batch_store() -> RegionalQueryPlanBatchStore:
    return MemoryRegionalQueryPlanBatchStore(items={}, order=[])


@dataclass
class CachedRegionalQueryPlanBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalQueryPlanBatchStore
    entries: dict[str, RegionalQueryPlanBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalQueryPlanBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalQueryPlanBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalQueryPlanBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalQueryPlanBatch]:
        return self.inner.list()


def new_cached_regional_query_plan_batch_store(
    inner: MemoryRegionalQueryPlanBatchStore,
    ttl: int,
    clock: Clock,
) -> RegionalQueryPlanBatchStore:
    return CachedRegionalQueryPlanBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalQueryPlanBatchQuery:
    """Selects regional query plan batches. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalQueryPlanBatch) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalQueryPlanBatch]) -> list[RegionalQueryPlanBatch]:
        matched: list[RegionalQueryPlanBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_query_plan_batches(
    store: RegionalQueryPlanBatchStore,
    query: RegionalQueryPlanBatchQuery,
) -> list[RegionalQueryPlanBatch]:
    return query.apply(store.list())


@dataclass
class RegionalQueryPlanBatchView:
    """How screens and exports show a regional query plan batch."""

    code_text: str
    title: str
    owner_team: str
    source_text: str
    drift: str
    freshness_hours: str
    visible: str
    amount_text: str
    category: str
    channel: str
    status_label: str


def to_regional_query_plan_batch_view(item: RegionalQueryPlanBatch) -> RegionalQueryPlanBatchView:
    return RegionalQueryPlanBatchView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 80),
        owner_team=item.owner_team,
        source_text=truncate(item.source, 40),
        drift=format(item.drift, ".2f"),
        freshness_hours=str(item.freshness_hours),
        visible=f"{item.visible}",
        amount_text=format(item.amount, ".2f"),
        category=item.category,
        channel=truncate(item.channel, 80),
        status_label=f"{item.status}".upper(),
    )


def to_regional_query_plan_batch_views(items: list[RegionalQueryPlanBatch]) -> list[RegionalQueryPlanBatchView]:
    views: list[RegionalQueryPlanBatchView] = []
    for item in items:
        views.append(to_regional_query_plan_batch_view(item))
    return views


def sum_regional_query_plan_batch_view(view: RegionalQueryPlanBatchView) -> float:
    parsed_drift = float(view.drift)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_amount = float(view.amount_text)
    return parsed_drift + float(parsed_freshness_hours) + parsed_amount


def classify_regional_query_plan_batch(score: float) -> str:
    """Names the band a regional query plan batch score falls in."""
    if score < 34.7:
        return "minimal"
    if score < 59.9:
        return "low"
    if score < 72.0:
        return "watch"
    if score < 76.9:
        return "critical"
    return "high"


def normalize_regional_query_plan_batch_code(code: str) -> str:
    """Puts a regional query plan batch code in its canonical RQPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQPB-"):
        return clean
    return f"RQPB-{clean.replace(' ', '-')}"


def probe_regional_query_plan_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-query-plan-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_query_plan_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_default_join_path_rollups_for_batch(items: list[DefaultJoinPathRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_query_plan_batches_from_rollup(
    items: list[DefaultJoinPathRollup],
) -> list[RegionalQueryPlanBatch]:
    out: list[RegionalQueryPlanBatch] = []
    for item in items:
        derived = new_regional_query_plan_batch(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_regional_query_plan_batch(item: RegionalQueryPlanBatch) -> str:
    return classify_join_path_budget(item.effective_value())


def summarize_default_dimension_exceptions_for_batch(items: list[DefaultDimensionException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_regional_query_plan_batches_from_exception(
    items: list[DefaultDimensionException],
) -> list[RegionalQueryPlanBatch]:
    out: list[RegionalQueryPlanBatch] = []
    for item in items:
        derived = new_regional_query_plan_batch(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_regional_query_plan_batch(item: RegionalQueryPlanBatch) -> str:
    return classify_dimension_assignment(item.effective_value())
