"""Default backfill requests: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.metric.weighted_backfill_agreement import (
    WeightedBackfillAgreement,
    classify_weighted_backfill_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultBackfillRequestStatus(StrEnum):
    """Where a default backfill request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultBackfillRequest:
    """One default backfill request, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    attempts: int
    rate: float
    discount: float
    margin: float
    version: int
    job_id: str
    phone: str
    attributes: dict[str, str]
    status: DefaultBackfillRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBackfillRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultBackfillRequestStatus) -> bool:
        match self.status:
            case DefaultBackfillRequestStatus.PLANNED:
                match next_:
                    case DefaultBackfillRequestStatus.CANCELLED:
                        return True
                return False
            case DefaultBackfillRequestStatus.SCHEDULED:
                match next_:
                    case DefaultBackfillRequestStatus.IN_PROGRESS | DefaultBackfillRequestStatus.COMPLETED:
                        return True
                return False
            case DefaultBackfillRequestStatus.IN_PROGRESS:
                match next_:
                    case DefaultBackfillRequestStatus.COMPLETED | DefaultBackfillRequestStatus.CANCELLED:
                        return True
                return False
            case DefaultBackfillRequestStatus.COMPLETED:
                return next_ == DefaultBackfillRequestStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultBackfillRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default backfill request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.discount - self.margin, 2)

    def copy(self) -> DefaultBackfillRequest:
        return DefaultBackfillRequest(
            code=self.code,
            name=self.name,
            currency=self.currency,
            attempts=self.attempts,
            rate=self.rate,
            discount=self.discount,
            margin=self.margin,
            version=self.version,
            job_id=self.job_id,
            phone=self.phone,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_backfill_request(code: str, name: str) -> DefaultBackfillRequest:
    """Starts a default backfill request in status planned."""
    return DefaultBackfillRequest(
        code=code,
        name=name,
        currency="",
        attempts=0,
        rate=0.0,
        discount=0.0,
        margin=0.0,
        version=0,
        job_id="",
        phone="",
        attributes={},
        status=DefaultBackfillRequestStatus.PLANNED,
    )


class DefaultBackfillRequestStore(Protocol):
    """Keeps default backfill requests by code."""

    def find(self, code: str) -> DefaultBackfillRequest | None: ...

    def save(self, item: DefaultBackfillRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultBackfillRequest]: ...


@dataclass
class MemoryDefaultBackfillRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultBackfillRequest]
    order: list[str]

    def find(self, code: str) -> DefaultBackfillRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultBackfillRequest) -> None:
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

    def list(self) -> list[DefaultBackfillRequest]:
        out: list[DefaultBackfillRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_backfill_request_store() -> DefaultBackfillRequestStore:
    return MemoryDefaultBackfillRequestStore(items={}, order=[])


@dataclass
class CachedDefaultBackfillRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultBackfillRequestStore
    entries: dict[str, DefaultBackfillRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultBackfillRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultBackfillRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultBackfillRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultBackfillRequest]:
        return self.inner.list()


def new_cached_default_backfill_request_store(
    inner: MemoryDefaultBackfillRequestStore,
    ttl: int,
    clock: Clock,
) -> DefaultBackfillRequestStore:
    return CachedDefaultBackfillRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultBackfillRequestQuery:
    """Selects default backfill requests. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultBackfillRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultBackfillRequest]) -> list[DefaultBackfillRequest]:
        matched: list[DefaultBackfillRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_backfill_requests(
    store: DefaultBackfillRequestStore,
    query: DefaultBackfillRequestQuery,
) -> list[DefaultBackfillRequest]:
    return query.apply(store.list())


class DefaultBackfillRequestAdjuster(Protocol):
    """One step of the default backfill request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultBackfillRequest, value: float) -> float: ...


@dataclass
class DefaultBackfillRequestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: DefaultBackfillRequest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class NameDefaultBackfillRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultBackfillRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultBackfillRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultBackfillRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultBackfillRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultBackfillRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultBackfillRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultBackfillRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultBackfillRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultBackfillRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultBackfillRequestEngine:
    """Runs the default backfill request steps in order and keeps a trace of each."""

    steps: list[DefaultBackfillRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultBackfillRequest) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultBackfillRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_backfill_request_engine() -> DefaultBackfillRequestEngine:
    return DefaultBackfillRequestEngine(
        steps=[DefaultBackfillRequestMarginOffsetAdjuster(weight=1.48), NameDefaultBackfillRequestAdjuster(factors={"west": 1.25, "central": 1.12, "north": 0.74}), CapDefaultBackfillRequestAdjuster(cap=28618.0), PercentDefaultBackfillRequestAdjuster(percent=16.8), TieredDefaultBackfillRequestAdjuster(bounds=[2067.0, 3054.0], rates=[0.88, 1.01]), MinimumDefaultBackfillRequestAdjuster(minimum=43.8)],
        trace=[],
        floor=0.6,
        ceiling=63138.7,
    )


@dataclass
class DefaultBackfillRequestReport:
    """Totals of default backfill requests by name."""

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


def build_default_backfill_request_report(
    title: str,
    items: list[DefaultBackfillRequest],
    clock: Clock,
) -> DefaultBackfillRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultBackfillRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_backfill_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_default_backfill_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-backfill-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_backfill_agreements_for_request(items: list[WeightedBackfillAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_backfill_requests_from_agreement(
    items: list[WeightedBackfillAgreement],
) -> list[DefaultBackfillRequest]:
    out: list[DefaultBackfillRequest] = []
    for item in items:
        derived = new_default_backfill_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_default_backfill_request(item: DefaultBackfillRequest) -> str:
    return classify_weighted_backfill_agreement(item.weighted_exposure())
