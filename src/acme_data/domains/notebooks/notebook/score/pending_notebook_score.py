"""Pending notebook scores: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.entry.schedule_policy import SchedulePolicy, classify_schedule_policy
from acme_data.domains.notebooks.snapshot.ledger.snapshot_ledger import snapshot_ledger_weight
from acme_data.domains.notebooks.snapshot.ledger.snapshot_milestone import SnapshotMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class PendingNotebookScoreStatus(StrEnum):
    """Where a pending notebook score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingNotebookScore:
    """A pending notebook score as the notebook team keeps it."""

    code: str
    name: str
    pinned: bool
    checksum: str
    threshold: float
    model_id: str
    region: str
    currency: str
    ratio: float
    revision: int
    priority: int
    status: PendingNotebookScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingNotebookScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingNotebookScoreStatus) -> bool:
        match self.status:
            case PendingNotebookScoreStatus.DRAFT:
                match next_:
                    case PendingNotebookScoreStatus.SUSPENDED | PendingNotebookScoreStatus.CLOSED:
                        return True
                return False
            case PendingNotebookScoreStatus.PENDING:
                return next_ == PendingNotebookScoreStatus.CLOSED
            case PendingNotebookScoreStatus.ACTIVE:
                match next_:
                    case PendingNotebookScoreStatus.SUSPENDED | PendingNotebookScoreStatus.CLOSED:
                        return True
                return False
            case PendingNotebookScoreStatus.SUSPENDED:
                match next_:
                    case PendingNotebookScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingNotebookScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending notebook score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'pending notebook score'} {self.code}"

    def projected_value(self) -> float:
        return round(self.threshold + float(self.revision), 2)

    def copy(self) -> PendingNotebookScore:
        return PendingNotebookScore(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            checksum=self.checksum,
            threshold=self.threshold,
            model_id=self.model_id,
            region=self.region,
            currency=self.currency,
            ratio=self.ratio,
            revision=self.revision,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_notebook_score(code: str, name: str) -> PendingNotebookScore:
    """Starts a pending notebook score in status draft."""
    return PendingNotebookScore(
        code=code,
        name=name,
        pinned=False,
        checksum="",
        threshold=0.0,
        model_id="",
        region="",
        currency="",
        ratio=0.0,
        revision=0,
        priority=0,
        status=PendingNotebookScoreStatus.DRAFT,
    )


class PendingNotebookScoreStore(Protocol):
    """Keeps pending notebook scores by code."""

    def find(self, code: str) -> PendingNotebookScore | None: ...

    def save(self, item: PendingNotebookScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingNotebookScore]: ...


@dataclass
class MemoryPendingNotebookScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingNotebookScore]
    order: list[str]

    def find(self, code: str) -> PendingNotebookScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingNotebookScore) -> None:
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

    def list(self) -> list[PendingNotebookScore]:
        out: list[PendingNotebookScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_notebook_score_store() -> PendingNotebookScoreStore:
    return MemoryPendingNotebookScoreStore(items={}, order=[])


@dataclass
class CachedPendingNotebookScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingNotebookScoreStore
    entries: dict[str, PendingNotebookScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingNotebookScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingNotebookScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingNotebookScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingNotebookScore]:
        return self.inner.list()


def new_cached_pending_notebook_score_store(
    inner: MemoryPendingNotebookScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingNotebookScoreStore:
    return CachedPendingNotebookScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingNotebookScoreQuery:
    """Selects pending notebook scores. Empty fields match all."""

    region: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingNotebookScore) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingNotebookScore]) -> list[PendingNotebookScore]:
        matched: list[PendingNotebookScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_notebook_scores(
    store: PendingNotebookScoreStore,
    query: PendingNotebookScoreQuery,
) -> list[PendingNotebookScore]:
    return query.apply(store.list())


class PendingNotebookScoreFactor(Protocol):
    """One step of the pending notebook score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingNotebookScore, value: float) -> float: ...


@dataclass
class RegionPendingNotebookScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PendingNotebookScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPendingNotebookScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingNotebookScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingNotebookScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingNotebookScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingNotebookScoreEngine:
    """Runs the pending notebook score steps in order and keeps a trace of each."""

    steps: list[PendingNotebookScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingNotebookScore) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingNotebookScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_notebook_score_engine() -> PendingNotebookScoreEngine:
    return PendingNotebookScoreEngine(
        steps=[RegionPendingNotebookScoreAdjuster(factors={"retail": 1.3, "south": 0.73, "east": 1.05}), TieredPendingNotebookScoreAdjuster(bounds=[1695.0, 5722.0, 7803.0, 9345.0], rates=[0.84, 1.19, 1.12, 1.13]), MinimumPendingNotebookScoreAdjuster(minimum=41.4)],
        trace=[],
        floor=3.0,
        ceiling=36447.8,
    )


@dataclass
class PendingNotebookScoreView:
    """How screens and exports show a pending notebook score."""

    code: str
    name: str
    pinned_text: str
    checksum: str
    threshold: str
    model_id: str
    region: str
    currency: str
    ratio: str
    revision: str
    priority: str
    status_label: str


def to_pending_notebook_score_view(item: PendingNotebookScore) -> PendingNotebookScoreView:
    return PendingNotebookScoreView(
        code=item.code,
        name=item.name,
        pinned_text=f"{item.pinned}",
        checksum=item.checksum,
        threshold=format(item.threshold, ".2f"),
        model_id=truncate(item.model_id, 40),
        region=item.region,
        currency=item.currency,
        ratio=format(item.ratio, ".2f"),
        revision=str(item.revision),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_pending_notebook_score_views(items: list[PendingNotebookScore]) -> list[PendingNotebookScoreView]:
    views: list[PendingNotebookScoreView] = []
    for item in items:
        views.append(to_pending_notebook_score_view(item))
    return views


def sum_pending_notebook_score_view(view: PendingNotebookScoreView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_ratio = float(view.ratio)
    parsed_revision = int(view.revision)
    return parsed_threshold + parsed_ratio + float(parsed_revision)


def classify_pending_notebook_score(score: float) -> str:
    """Names the band a pending notebook score score falls in."""
    if score < 13.8:
        return "high"
    if score < 36.9:
        return "low"
    if score < 94.4:
        return "critical"
    return "minimal"


def pending_notebook_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_schedule_policies_for_score(items: list[SchedulePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_notebook_scores_from_policy(items: list[SchedulePolicy]) -> list[PendingNotebookScore]:
    out: list[PendingNotebookScore] = []
    for item in items:
        derived = new_pending_notebook_score(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_pending_notebook_score(item: PendingNotebookScore) -> str:
    return classify_schedule_policy(item.projected_value())


def summarize_snapshot_milestones_for_score(items: list[SnapshotMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_pending_notebook_scores_from_milestone(items: list[SnapshotMilestone]) -> list[PendingNotebookScore]:
    out: list[PendingNotebookScore] = []
    for item in items:
        derived = new_pending_notebook_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_pending_notebook_score(item: PendingNotebookScore) -> float:
    return snapshot_ledger_weight(3, True)
