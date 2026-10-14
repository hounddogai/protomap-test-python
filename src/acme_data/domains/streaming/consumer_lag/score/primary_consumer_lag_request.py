"""Primary consumer lag requests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryConsumerLagRequestStatus(StrEnum):
    """Where a primary consumer lag request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryConsumerLagRequest:
    """The record of a primary consumer lag request and its current status."""

    code: str
    title: str
    sample_rate: float
    row_count: int
    watermark: int
    window_days: int
    status: PrimaryConsumerLagRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsumerLagRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsumerLagRequestStatus) -> bool:
        match self.status:
            case PrimaryConsumerLagRequestStatus.OPEN:
                return next_ == PrimaryConsumerLagRequestStatus.RESOLVED
            case PrimaryConsumerLagRequestStatus.IN_REVIEW:
                match next_:
                    case PrimaryConsumerLagRequestStatus.REOPENED:
                        return True
                return False
            case PrimaryConsumerLagRequestStatus.RESOLVED:
                match next_:
                    case PrimaryConsumerLagRequestStatus.ARCHIVED:
                        return True
                return False
            case PrimaryConsumerLagRequestStatus.REOPENED:
                return next_ == PrimaryConsumerLagRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryConsumerLagRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consumer lag request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary consumer lag request'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.window_days) * float(self.row_count), 2)

    def copy(self) -> PrimaryConsumerLagRequest:
        return PrimaryConsumerLagRequest(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            watermark=self.watermark,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_consumer_lag_request(code: str, title: str) -> PrimaryConsumerLagRequest:
    """Starts a primary consumer lag request in status open."""
    return PrimaryConsumerLagRequest(
        code=code,
        title=title,
        sample_rate=0.0,
        row_count=0,
        watermark=0,
        window_days=0,
        status=PrimaryConsumerLagRequestStatus.OPEN,
    )


class PrimaryConsumerLagRequestStore(Protocol):
    """Keeps primary consumer lag requests by code."""

    def find(self, code: str) -> PrimaryConsumerLagRequest | None: ...

    def save(self, item: PrimaryConsumerLagRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsumerLagRequest]: ...


@dataclass
class MemoryPrimaryConsumerLagRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsumerLagRequest]
    order: list[str]

    def find(self, code: str) -> PrimaryConsumerLagRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsumerLagRequest) -> None:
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

    def list(self) -> list[PrimaryConsumerLagRequest]:
        out: list[PrimaryConsumerLagRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consumer_lag_request_store() -> PrimaryConsumerLagRequestStore:
    return MemoryPrimaryConsumerLagRequestStore(items={}, order=[])


@dataclass
class CachedPrimaryConsumerLagRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsumerLagRequestStore
    entries: dict[str, PrimaryConsumerLagRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsumerLagRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsumerLagRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsumerLagRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsumerLagRequest]:
        return self.inner.list()


def new_cached_primary_consumer_lag_request_store(
    inner: MemoryPrimaryConsumerLagRequestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsumerLagRequestStore:
    return CachedPrimaryConsumerLagRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsumerLagRequestQuery:
    """Selects primary consumer lag requests. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsumerLagRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsumerLagRequest]) -> list[PrimaryConsumerLagRequest]:
        matched: list[PrimaryConsumerLagRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consumer_lag_requests(
    store: PrimaryConsumerLagRequestStore,
    query: PrimaryConsumerLagRequestQuery,
) -> list[PrimaryConsumerLagRequest]:
    return query.apply(store.list())


class PrimaryConsumerLagRequestFactor(Protocol):
    """One step of the primary consumer lag request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConsumerLagRequest, value: float) -> float: ...


@dataclass
class CapPrimaryConsumerLagRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryConsumerLagRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPrimaryConsumerLagRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryConsumerLagRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryConsumerLagRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryConsumerLagRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPrimaryConsumerLagRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryConsumerLagRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryConsumerLagRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryConsumerLagRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryConsumerLagRequestWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: PrimaryConsumerLagRequest, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class PrimaryConsumerLagRequestEngine:
    """Runs the primary consumer lag request steps in order and keeps a trace of each."""

    steps: list[PrimaryConsumerLagRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryConsumerLagRequest) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[PrimaryConsumerLagRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_consumer_lag_request_engine() -> PrimaryConsumerLagRequestEngine:
    return PrimaryConsumerLagRequestEngine(
        steps=[CapPrimaryConsumerLagRequestAdjuster(cap=48703.0), TieredPrimaryConsumerLagRequestAdjuster(bounds=[3535.0, 5605.0], rates=[1.13, 1.01]), RoundingPrimaryConsumerLagRequestAdjuster(step=0.5), PercentPrimaryConsumerLagRequestAdjuster(percent=16.4), MinimumPrimaryConsumerLagRequestAdjuster(minimum=14.6), PrimaryConsumerLagRequestWindowDaysOffsetAdjuster(weight=0.35)],
        trace=[],
        floor=0.6,
        ceiling=90915.4,
    )


@dataclass
class PrimaryConsumerLagRequestReport:
    """Totals of primary consumer lag requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_consumer_lag_request_report(
    title: str,
    items: list[PrimaryConsumerLagRequest],
    clock: Clock,
) -> PrimaryConsumerLagRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryConsumerLagRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_consumer_lag_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_consumer_lag_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-consumer-lag-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_consumer_lag_request_code(code: str) -> str:
    """Puts a primary consumer lag request code in its canonical PCLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCLR-"):
        return clean
    return f"PCLR-{clean.replace(' ', '-')}"
