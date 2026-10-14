"""Default certification requests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultCertificationRequestStatus(StrEnum):
    """Where a default certification request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultCertificationRequest:
    """The record of a default certification request and its current status."""

    code: str
    title: str
    reviewer: str
    column: str
    currency: str
    drift: float
    locale: str
    status: DefaultCertificationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCertificationRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultCertificationRequestStatus) -> bool:
        match self.status:
            case DefaultCertificationRequestStatus.PLANNED:
                return next_ == DefaultCertificationRequestStatus.CANCELLED
            case DefaultCertificationRequestStatus.SCHEDULED:
                return next_ == DefaultCertificationRequestStatus.COMPLETED
            case DefaultCertificationRequestStatus.IN_PROGRESS:
                match next_:
                    case DefaultCertificationRequestStatus.COMPLETED | DefaultCertificationRequestStatus.CANCELLED:
                        return True
                return False
            case DefaultCertificationRequestStatus.COMPLETED:
                return next_ == DefaultCertificationRequestStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultCertificationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default certification request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> DefaultCertificationRequest:
        return DefaultCertificationRequest(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            column=self.column,
            currency=self.currency,
            drift=self.drift,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_certification_request(code: str, title: str) -> DefaultCertificationRequest:
    """Starts a default certification request in status planned."""
    return DefaultCertificationRequest(
        code=code,
        title=title,
        reviewer="",
        column="",
        currency="",
        drift=0.0,
        locale="",
        status=DefaultCertificationRequestStatus.PLANNED,
    )


class DefaultCertificationRequestStore(Protocol):
    """Keeps default certification requests by code."""

    def find(self, code: str) -> DefaultCertificationRequest | None: ...

    def save(self, item: DefaultCertificationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCertificationRequest]: ...


@dataclass
class MemoryDefaultCertificationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCertificationRequest]
    order: list[str]

    def find(self, code: str) -> DefaultCertificationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCertificationRequest) -> None:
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

    def list(self) -> list[DefaultCertificationRequest]:
        out: list[DefaultCertificationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_certification_request_store() -> DefaultCertificationRequestStore:
    return MemoryDefaultCertificationRequestStore(items={}, order=[])


@dataclass
class CachedDefaultCertificationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCertificationRequestStore
    entries: dict[str, DefaultCertificationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCertificationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCertificationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCertificationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCertificationRequest]:
        return self.inner.list()


def new_cached_default_certification_request_store(
    inner: MemoryDefaultCertificationRequestStore,
    ttl: int,
    clock: Clock,
) -> DefaultCertificationRequestStore:
    return CachedDefaultCertificationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCertificationRequestQuery:
    """Selects default certification requests. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCertificationRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCertificationRequest]) -> list[DefaultCertificationRequest]:
        matched: list[DefaultCertificationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_certification_requests(
    store: DefaultCertificationRequestStore,
    query: DefaultCertificationRequestQuery,
) -> list[DefaultCertificationRequest]:
    return query.apply(store.list())


class DefaultCertificationRequestAdjuster(Protocol):
    """One step of the default certification request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCertificationRequest, value: float) -> float: ...


@dataclass
class RoundingDefaultCertificationRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCertificationRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultCertificationRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCertificationRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleDefaultCertificationRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DefaultCertificationRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultCertificationRequestDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: DefaultCertificationRequest, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredDefaultCertificationRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCertificationRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultCertificationRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCertificationRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultCertificationRequestEngine:
    """Runs the default certification request steps in order and keeps a trace of each."""

    steps: list[DefaultCertificationRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultCertificationRequest) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultCertificationRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_certification_request_engine() -> DefaultCertificationRequestEngine:
    return DefaultCertificationRequestEngine(
        steps=[RoundingDefaultCertificationRequestAdjuster(step=0.05), PercentDefaultCertificationRequestAdjuster(percent=2.7), LocaleDefaultCertificationRequestAdjuster(factors={"south": 1.34, "north": 1.31, "central": 1.13}), DefaultCertificationRequestDriftOffsetAdjuster(weight=1.46), TieredDefaultCertificationRequestAdjuster(bounds=[1294.0, 2094.0, 8504.0, 8547.0], rates=[0.98, 0.93, 1.13, 0.85]), CapDefaultCertificationRequestAdjuster(cap=31956.0)],
        trace=[],
        floor=3.6,
        ceiling=41391.6,
    )


@dataclass
class DefaultCertificationRequestReport:
    """Totals of default certification requests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_default_certification_request_report(
    title: str,
    items: list[DefaultCertificationRequest],
    clock: Clock,
) -> DefaultCertificationRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultCertificationRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_certification_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87932.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87932.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_certification_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-certification-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def default_certification_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_default_certification_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
