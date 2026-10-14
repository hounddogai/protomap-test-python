"""Strict measure requests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictMeasureRequestStatus(StrEnum):
    """Where a strict measure request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictMeasureRequest:
    """A strict measure request as the measure team keeps it."""

    code: str
    title: str
    segment: str
    attributes: dict[str, str]
    retries: int
    category: str
    partition: str
    score: float
    visible: bool
    status: StrictMeasureRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMeasureRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictMeasureRequestStatus) -> bool:
        match self.status:
            case StrictMeasureRequestStatus.CREATED:
                return next_ == StrictMeasureRequestStatus.VALIDATED
            case StrictMeasureRequestStatus.VALIDATED:
                return next_ == StrictMeasureRequestStatus.PUBLISHED or next_ == StrictMeasureRequestStatus.RETIRED
            case StrictMeasureRequestStatus.PUBLISHED:
                match next_:
                    case StrictMeasureRequestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMeasureRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict measure request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict measure request'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.retries) * self.score, 2)

    def copy(self) -> StrictMeasureRequest:
        return StrictMeasureRequest(
            code=self.code,
            title=self.title,
            segment=self.segment,
            attributes=self.attributes,
            retries=self.retries,
            category=self.category,
            partition=self.partition,
            score=self.score,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_measure_request(code: str, title: str) -> StrictMeasureRequest:
    """Starts a strict measure request in status created."""
    return StrictMeasureRequest(
        code=code,
        title=title,
        segment="",
        attributes={},
        retries=0,
        category="",
        partition="",
        score=0.0,
        visible=False,
        status=StrictMeasureRequestStatus.CREATED,
    )


class StrictMeasureRequestStore(Protocol):
    """Keeps strict measure requests by code."""

    def find(self, code: str) -> StrictMeasureRequest | None: ...

    def save(self, item: StrictMeasureRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMeasureRequest]: ...


@dataclass
class MemoryStrictMeasureRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMeasureRequest]
    order: list[str]

    def find(self, code: str) -> StrictMeasureRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMeasureRequest) -> None:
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

    def list(self) -> list[StrictMeasureRequest]:
        out: list[StrictMeasureRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_measure_request_store() -> StrictMeasureRequestStore:
    return MemoryStrictMeasureRequestStore(items={}, order=[])


@dataclass
class CachedStrictMeasureRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMeasureRequestStore
    entries: dict[str, StrictMeasureRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMeasureRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMeasureRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMeasureRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMeasureRequest]:
        return self.inner.list()


def new_cached_strict_measure_request_store(
    inner: MemoryStrictMeasureRequestStore,
    ttl: int,
    clock: Clock,
) -> StrictMeasureRequestStore:
    return CachedStrictMeasureRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMeasureRequestQuery:
    """Selects strict measure requests. Empty fields match all."""

    segment: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMeasureRequest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMeasureRequest]) -> list[StrictMeasureRequest]:
        matched: list[StrictMeasureRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_measure_requests(
    store: StrictMeasureRequestStore,
    query: StrictMeasureRequestQuery,
) -> list[StrictMeasureRequest]:
    return query.apply(store.list())


class StrictMeasureRequestStep(Protocol):
    """One step of the strict measure request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMeasureRequest, value: float) -> float: ...


@dataclass
class StrictMeasureRequestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: StrictMeasureRequest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CapStrictMeasureRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictMeasureRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentStrictMeasureRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictMeasureRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictMeasureRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictMeasureRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictMeasureRequestEngine:
    """Runs the strict measure request steps in order and keeps a trace of each."""

    steps: list[StrictMeasureRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictMeasureRequest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[StrictMeasureRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_measure_request_engine() -> StrictMeasureRequestEngine:
    return StrictMeasureRequestEngine(
        steps=[StrictMeasureRequestScoreOffsetAdjuster(weight=0.77), CapStrictMeasureRequestAdjuster(cap=23055.0), SegmentStrictMeasureRequestAdjuster(factors={"west": 0.91}), PercentStrictMeasureRequestAdjuster(percent=-8.0)],
        trace=[],
        floor=3.2,
        ceiling=40812.6,
    )


@dataclass
class StrictMeasureRequestReport:
    """Totals of strict measure requests by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_strict_measure_request_report(
    title: str,
    items: list[StrictMeasureRequest],
    clock: Clock,
) -> StrictMeasureRequestReport:
    groups: dict[str, list[StrictMeasureRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictMeasureRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return StrictMeasureRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_measure_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_strict_measure_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-measure-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
