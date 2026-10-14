"""Domain requests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainRequestStatus(StrEnum):
    """Where a domain request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainRequest:
    """A domain request as the domain team keeps it."""

    code: str
    title: str
    timezone: str
    retries: int
    visible: bool
    accuracy: float
    country: str
    window_days: int
    status: DomainRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainRequestStatus) -> bool:
        match self.status:
            case DomainRequestStatus.IDLE:
                return next_ == DomainRequestStatus.STOPPED
            case DomainRequestStatus.WARMING:
                return next_ == DomainRequestStatus.DRAINING
            case DomainRequestStatus.READY:
                match next_:
                    case DomainRequestStatus.DRAINING | DomainRequestStatus.STOPPED:
                        return True
                return False
            case DomainRequestStatus.DRAINING:
                return next_ == DomainRequestStatus.STOPPED
        return False

    def move_to(self, next_: DomainRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.window_days) - float(self.retries), 2)

    def copy(self) -> DomainRequest:
        return DomainRequest(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            retries=self.retries,
            visible=self.visible,
            accuracy=self.accuracy,
            country=self.country,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_domain_request(code: str, title: str) -> DomainRequest:
    """Starts a domain request in status idle."""
    return DomainRequest(
        code=code,
        title=title,
        timezone="",
        retries=0,
        visible=False,
        accuracy=0.0,
        country="",
        window_days=0,
        status=DomainRequestStatus.IDLE,
    )


class DomainRequestStore(Protocol):
    """Keeps domain requests by code."""

    def find(self, code: str) -> DomainRequest | None: ...

    def save(self, item: DomainRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainRequest]: ...


@dataclass
class MemoryDomainRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainRequest]
    order: list[str]

    def find(self, code: str) -> DomainRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainRequest) -> None:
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

    def list(self) -> list[DomainRequest]:
        out: list[DomainRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_request_store() -> DomainRequestStore:
    return MemoryDomainRequestStore(items={}, order=[])


@dataclass
class CachedDomainRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainRequestStore
    entries: dict[str, DomainRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainRequest]:
        return self.inner.list()


def new_cached_domain_request_store(inner: MemoryDomainRequestStore, ttl: int, clock: Clock) -> DomainRequestStore:
    return CachedDomainRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainRequestQuery:
    """Selects domain requests. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainRequest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainRequest]) -> list[DomainRequest]:
        matched: list[DomainRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_requests(store: DomainRequestStore, query: DomainRequestQuery) -> list[DomainRequest]:
    return query.apply(store.list())


class DomainRequestStep(Protocol):
    """One step of the domain request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainRequest, value: float) -> float: ...


@dataclass
class DomainRequestRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DomainRequest, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredDomainRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryDomainRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DomainRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDomainRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDomainRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDomainRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainRequestEngine:
    """Runs the domain request steps in order and keeps a trace of each."""

    steps: list[DomainRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainRequest) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[DomainRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_request_engine() -> DomainRequestEngine:
    return DomainRequestEngine(
        steps=[DomainRequestRetriesOffsetAdjuster(weight=1.03), TieredDomainRequestAdjuster(bounds=[470.0, 1750.0, 7791.0], rates=[0.85, 1.01, 0.98]), CountryDomainRequestAdjuster(factors={"retail": 1.12, "north": 0.7, "west": 1.02}), MinimumDomainRequestAdjuster(minimum=49.1), CapDomainRequestAdjuster(cap=5318.0), PercentDomainRequestAdjuster(percent=19.6)],
        trace=[],
        floor=3.6,
        ceiling=83090.9,
    )


@dataclass
class DomainRequestReport:
    """Totals of domain requests by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_domain_request_report(title: str, items: list[DomainRequest], clock: Clock) -> DomainRequestReport:
    groups: dict[str, list[DomainRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return DomainRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_domain_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def domain_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_domain_request_code(code: str) -> str:
    """Puts a domain request code in its canonical DR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DR-"):
        return clean
    return f"DR-{clean.replace(' ', '-')}"
