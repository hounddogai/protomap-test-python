"""Incident requests: the record, its stores, calculation, reports, and policies."""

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


class IncidentRequestStatus(StrEnum):
    """Where a incident request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IncidentRequest:
    """A incident request. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    contact_email: str
    grace_days: int
    floor_value: float
    pinned: bool
    checksum: str
    status: IncidentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IncidentRequestStatus) -> bool:
        match self.status:
            case IncidentRequestStatus.PROPOSED:
                return next_ == IncidentRequestStatus.APPROVED or next_ == IncidentRequestStatus.REJECTED
            case IncidentRequestStatus.APPROVED:
                return next_ == IncidentRequestStatus.WITHDRAWN
            case IncidentRequestStatus.REJECTED:
                return next_ == IncidentRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: IncidentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) * self.amount, 2)

    def copy(self) -> IncidentRequest:
        return IncidentRequest(
            code=self.code,
            title=self.title,
            amount=self.amount,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            floor_value=self.floor_value,
            pinned=self.pinned,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_incident_request(code: str, title: str) -> IncidentRequest:
    """Starts a incident request in status proposed."""
    return IncidentRequest(
        code=code,
        title=title,
        amount=0.0,
        contact_email="",
        grace_days=0,
        floor_value=0.0,
        pinned=False,
        checksum="",
        status=IncidentRequestStatus.PROPOSED,
    )


class IncidentRequestStore(Protocol):
    """Keeps incident requests by code."""

    def find(self, code: str) -> IncidentRequest | None: ...

    def save(self, item: IncidentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentRequest]: ...


@dataclass
class MemoryIncidentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentRequest]
    order: list[str]

    def find(self, code: str) -> IncidentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentRequest) -> None:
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

    def list(self) -> list[IncidentRequest]:
        out: list[IncidentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_request_store() -> IncidentRequestStore:
    return MemoryIncidentRequestStore(items={}, order=[])


@dataclass
class CachedIncidentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentRequestStore
    entries: dict[str, IncidentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentRequest]:
        return self.inner.list()


def new_cached_incident_request_store(
    inner: MemoryIncidentRequestStore,
    ttl: int,
    clock: Clock,
) -> IncidentRequestStore:
    return CachedIncidentRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentRequestQuery:
    """Selects incident requests. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentRequest]) -> list[IncidentRequest]:
        matched: list[IncidentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_requests(store: IncidentRequestStore, query: IncidentRequestQuery) -> list[IncidentRequest]:
    return query.apply(store.list())


class IncidentRequestStep(Protocol):
    """One step of the incident request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentRequest, value: float) -> float: ...


@dataclass
class TitleIncidentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: IncidentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumIncidentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentIncidentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIncidentRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIncidentRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IncidentRequestEngine:
    """Runs the incident request steps in order and keeps a trace of each."""

    steps: list[IncidentRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentRequest) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[IncidentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_request_engine() -> IncidentRequestEngine:
    return IncidentRequestEngine(
        steps=[TitleIncidentRequestAdjuster(factors={"west": 1.34}), MinimumIncidentRequestAdjuster(minimum=1.8), PercentIncidentRequestAdjuster(percent=-5.6), RoundingIncidentRequestAdjuster(step=1.0), TieredIncidentRequestAdjuster(bounds=[1788.0, 2822.0, 4758.0, 5014.0], rates=[0.82, 0.87, 0.95, 0.88])],
        trace=[],
        floor=2.3,
        ceiling=96613.0,
    )


@dataclass
class IncidentRequestReport:
    """Totals of incident requests by title."""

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


def build_incident_request_report(title: str, items: list[IncidentRequest], clock: Clock) -> IncidentRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return IncidentRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_incident_request_code(code: str) -> str:
    """Puts a incident request code in its canonical IR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IR-"):
        return clean
    return f"IR-{clean.replace(' ', '-')}"


def merge_incident_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_incident_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
