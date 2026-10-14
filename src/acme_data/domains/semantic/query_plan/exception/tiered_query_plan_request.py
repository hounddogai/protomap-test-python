"""Tiered query plan requests: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.schedule.cache_entry_schedule import CacheEntrySchedule
from acme_data.domains.semantic.cache_entry.schedule.pending_cache_entry_claim import (
    normalize_pending_cache_entry_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredQueryPlanRequestStatus(StrEnum):
    """Where a tiered query plan request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredQueryPlanRequest:
    """One tiered query plan request, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    version: int
    checksum: str
    status: TieredQueryPlanRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryPlanRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryPlanRequestStatus) -> bool:
        match self.status:
            case TieredQueryPlanRequestStatus.REQUESTED:
                match next_:
                    case TieredQueryPlanRequestStatus.EXPIRED:
                        return True
                return False
            case TieredQueryPlanRequestStatus.GRANTED:
                match next_:
                    case TieredQueryPlanRequestStatus.REVOKED | TieredQueryPlanRequestStatus.EXPIRED:
                        return True
                return False
            case TieredQueryPlanRequestStatus.REVOKED:
                return next_ == TieredQueryPlanRequestStatus.EXPIRED
        return False

    def move_to(self, next_: TieredQueryPlanRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query plan request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(float(self.version) + float(self.retries), 2)

    def copy(self) -> TieredQueryPlanRequest:
        return TieredQueryPlanRequest(
            code=self.code,
            title=self.title,
            retries=self.retries,
            version=self.version,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_query_plan_request(code: str, title: str) -> TieredQueryPlanRequest:
    """Starts a tiered query plan request in status requested."""
    return TieredQueryPlanRequest(
        code=code,
        title=title,
        retries=0,
        version=0,
        checksum="",
        status=TieredQueryPlanRequestStatus.REQUESTED,
    )


class TieredQueryPlanRequestStore(Protocol):
    """Keeps tiered query plan requests by code."""

    def find(self, code: str) -> TieredQueryPlanRequest | None: ...

    def save(self, item: TieredQueryPlanRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQueryPlanRequest]: ...


@dataclass
class MemoryTieredQueryPlanRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQueryPlanRequest]
    order: list[str]

    def find(self, code: str) -> TieredQueryPlanRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQueryPlanRequest) -> None:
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

    def list(self) -> list[TieredQueryPlanRequest]:
        out: list[TieredQueryPlanRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_query_plan_request_store() -> TieredQueryPlanRequestStore:
    return MemoryTieredQueryPlanRequestStore(items={}, order=[])


@dataclass
class CachedTieredQueryPlanRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQueryPlanRequestStore
    entries: dict[str, TieredQueryPlanRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQueryPlanRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQueryPlanRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQueryPlanRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQueryPlanRequest]:
        return self.inner.list()


def new_cached_tiered_query_plan_request_store(
    inner: MemoryTieredQueryPlanRequestStore,
    ttl: int,
    clock: Clock,
) -> TieredQueryPlanRequestStore:
    return CachedTieredQueryPlanRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQueryPlanRequestQuery:
    """Selects tiered query plan requests. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQueryPlanRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQueryPlanRequest]) -> list[TieredQueryPlanRequest]:
        matched: list[TieredQueryPlanRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_query_plan_requests(
    store: TieredQueryPlanRequestStore,
    query: TieredQueryPlanRequestQuery,
) -> list[TieredQueryPlanRequest]:
    return query.apply(store.list())


class TieredQueryPlanRequestFactor(Protocol):
    """One step of the tiered query plan request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQueryPlanRequest, value: float) -> float: ...


@dataclass
class FlaggedTieredQueryPlanRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredQueryPlanRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredQueryPlanRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredQueryPlanRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleTieredQueryPlanRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredQueryPlanRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredQueryPlanRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredQueryPlanRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredQueryPlanRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredQueryPlanRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredQueryPlanRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredQueryPlanRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryPlanRequestEngine:
    """Runs the tiered query plan request steps in order and keeps a trace of each."""

    steps: list[TieredQueryPlanRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredQueryPlanRequest) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[TieredQueryPlanRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_query_plan_request_engine(flags: Registry) -> TieredQueryPlanRequestEngine:
    return TieredQueryPlanRequestEngine(
        steps=[FlaggedTieredQueryPlanRequestAdjuster(flags=flags, flag="tiered-query-plan-request-weighted", percent=4.4), TieredTieredQueryPlanRequestAdjuster(bounds=[3677.0, 7316.0], rates=[0.81, 1.01]), TitleTieredQueryPlanRequestAdjuster(factors={"east": 1.09}), RoundingTieredQueryPlanRequestAdjuster(step=5.0), PercentTieredQueryPlanRequestAdjuster(percent=5.4), CapTieredQueryPlanRequestAdjuster(cap=49314.0)],
        trace=[],
        floor=2.6,
        ceiling=10210.8,
    )


@dataclass
class TieredQueryPlanRequestView:
    """How screens and exports show a tiered query plan request."""

    code: str
    title: str
    retries_text: str
    version_text: str
    checksum: str
    status_label: str


def to_tiered_query_plan_request_view(item: TieredQueryPlanRequest) -> TieredQueryPlanRequestView:
    return TieredQueryPlanRequestView(
        code=item.code,
        title=item.title,
        retries_text=str(item.retries),
        version_text=str(item.version),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_plan_request_views(items: list[TieredQueryPlanRequest]) -> list[TieredQueryPlanRequestView]:
    views: list[TieredQueryPlanRequestView] = []
    for item in items:
        views.append(to_tiered_query_plan_request_view(item))
    return views


def sum_tiered_query_plan_request_view(view: TieredQueryPlanRequestView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_version = int(view.version_text)
    return float(parsed_retries) + float(parsed_version)


def classify_tiered_query_plan_request(score: float) -> str:
    """Names the band a tiered query plan request score falls in."""
    if score < 83.9:
        return "minimal"
    if score < 96.2:
        return "ok"
    return "watch"


def normalize_tiered_query_plan_request_code(code: str) -> str:
    """Puts a tiered query plan request code in its canonical TQPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQPR-"):
        return clean
    return f"TQPR-{clean.replace(' ', '-')}"


def tiered_query_plan_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94109.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94109.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_query_plan_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cache_entry_schedules_for_request(items: list[CacheEntrySchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_tiered_query_plan_requests_from_schedule(
    items: list[CacheEntrySchedule],
) -> list[TieredQueryPlanRequest]:
    out: list[TieredQueryPlanRequest] = []
    for item in items:
        derived = new_tiered_query_plan_request(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_tiered_query_plan_request(item: TieredQueryPlanRequest) -> str:
    return normalize_pending_cache_entry_claim_code(item.code)
