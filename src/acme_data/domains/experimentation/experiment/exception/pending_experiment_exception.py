"""Pending experiment exceptions: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PendingExperimentExceptionStatus(StrEnum):
    """Where a pending experiment exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingExperimentException:
    """A pending experiment exception as the experiment team keeps it."""

    code: str
    title: str
    region: str
    bytes_scanned: int
    column: str
    archived: bool
    notes: str
    budget: float
    status: PendingExperimentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExperimentExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingExperimentExceptionStatus) -> bool:
        match self.status:
            case PendingExperimentExceptionStatus.PROPOSED:
                match next_:
                    case PendingExperimentExceptionStatus.REJECTED | PendingExperimentExceptionStatus.WITHDRAWN:
                        return True
                return False
            case PendingExperimentExceptionStatus.APPROVED:
                return next_ == PendingExperimentExceptionStatus.REJECTED or next_ == PendingExperimentExceptionStatus.WITHDRAWN
            case PendingExperimentExceptionStatus.REJECTED:
                match next_:
                    case PendingExperimentExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingExperimentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending experiment exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.bytes_scanned) + self.budget, 2)

    def copy(self) -> PendingExperimentException:
        return PendingExperimentException(
            code=self.code,
            title=self.title,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            archived=self.archived,
            notes=self.notes,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_experiment_exception(code: str, title: str) -> PendingExperimentException:
    """Starts a pending experiment exception in status proposed."""
    return PendingExperimentException(
        code=code,
        title=title,
        region="",
        bytes_scanned=0,
        column="",
        archived=False,
        notes="",
        budget=0.0,
        status=PendingExperimentExceptionStatus.PROPOSED,
    )


class PendingExperimentExceptionStore(Protocol):
    """Keeps pending experiment exceptions by code."""

    def find(self, code: str) -> PendingExperimentException | None: ...

    def save(self, item: PendingExperimentException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExperimentException]: ...


@dataclass
class MemoryPendingExperimentExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExperimentException]
    order: list[str]

    def find(self, code: str) -> PendingExperimentException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExperimentException) -> None:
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

    def list(self) -> list[PendingExperimentException]:
        out: list[PendingExperimentException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_experiment_exception_store() -> PendingExperimentExceptionStore:
    return MemoryPendingExperimentExceptionStore(items={}, order=[])


@dataclass
class CachedPendingExperimentExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExperimentExceptionStore
    entries: dict[str, PendingExperimentException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExperimentException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExperimentException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExperimentException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExperimentException]:
        return self.inner.list()


def new_cached_pending_experiment_exception_store(
    inner: MemoryPendingExperimentExceptionStore,
    ttl: int,
    clock: Clock,
) -> PendingExperimentExceptionStore:
    return CachedPendingExperimentExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExperimentExceptionQuery:
    """Selects pending experiment exceptions. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExperimentException) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExperimentException]) -> list[PendingExperimentException]:
        matched: list[PendingExperimentException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_experiment_exceptions(
    store: PendingExperimentExceptionStore,
    query: PendingExperimentExceptionQuery,
) -> list[PendingExperimentException]:
    return query.apply(store.list())


class PendingExperimentExceptionAdjuster(Protocol):
    """One step of the pending experiment exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingExperimentException, value: float) -> float: ...


@dataclass
class TieredPendingExperimentExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingExperimentException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingExperimentExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingExperimentException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPendingExperimentExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingExperimentException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPendingExperimentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingExperimentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingExperimentExceptionBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: PendingExperimentException, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class PendingExperimentExceptionEngine:
    """Runs the pending experiment exception steps in order and keeps a trace of each."""

    steps: list[PendingExperimentExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingExperimentException) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PendingExperimentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_experiment_exception_engine(flags: Registry) -> PendingExperimentExceptionEngine:
    return PendingExperimentExceptionEngine(
        steps=[TieredPendingExperimentExceptionAdjuster(bounds=[2184.0, 6575.0, 9303.0], rates=[0.99, 0.96, 0.85]), RoundingPendingExperimentExceptionAdjuster(step=5.0), PercentPendingExperimentExceptionAdjuster(percent=-20.2), FlaggedPendingExperimentExceptionAdjuster(flags=flags, flag="pending-experiment-exception-scheduled", percent=9.6), PendingExperimentExceptionBudgetOffsetAdjuster(weight=1.25)],
        trace=[],
        floor=1.9,
        ceiling=48203.3,
    )


@dataclass
class PendingExperimentExceptionView:
    """How screens and exports show a pending experiment exception."""

    code: str
    title_text: str
    region_text: str
    bytes_scanned: str
    column: str
    archived: str
    notes_text: str
    budget_text: str
    status_label: str


def to_pending_experiment_exception_view(item: PendingExperimentException) -> PendingExperimentExceptionView:
    return PendingExperimentExceptionView(
        code=item.code,
        title_text=item.title,
        region_text=truncate(item.region, 64),
        bytes_scanned=str(item.bytes_scanned),
        column=item.column,
        archived=f"{item.archived}",
        notes_text=truncate(item.notes, 120),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_experiment_exception_views(
    items: list[PendingExperimentException],
) -> list[PendingExperimentExceptionView]:
    views: list[PendingExperimentExceptionView] = []
    for item in items:
        views.append(to_pending_experiment_exception_view(item))
    return views


def sum_pending_experiment_exception_view(view: PendingExperimentExceptionView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_budget = float(view.budget_text)
    return float(parsed_bytes_scanned) + parsed_budget


def pending_experiment_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_pending_experiment_exception(score: float) -> str:
    """Names the band a pending experiment exception score falls in."""
    if score < 86.0:
        return "low"
    if score < 94.4:
        return "ok"
    return "high"


def pending_experiment_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
