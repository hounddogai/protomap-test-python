"""Consent requests: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ConsentRequestStatus(StrEnum):
    """Where a consent request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentRequest:
    """The record of a consent request and its current status."""

    code: str
    label: str
    version: int
    cost: float
    expires_at: int
    channel: str
    score: float
    floor_value: float
    checksum: str
    status: ConsentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentRequestStatus) -> bool:
        match self.status:
            case ConsentRequestStatus.DRAFT:
                match next_:
                    case ConsentRequestStatus.PENDING | ConsentRequestStatus.CLOSED:
                        return True
                return False
            case ConsentRequestStatus.PENDING:
                match next_:
                    case ConsentRequestStatus.ACTIVE | ConsentRequestStatus.CLOSED:
                        return True
                return False
            case ConsentRequestStatus.ACTIVE:
                return next_ == ConsentRequestStatus.SUSPENDED or next_ == ConsentRequestStatus.CLOSED
            case ConsentRequestStatus.SUSPENDED:
                return next_ == ConsentRequestStatus.CLOSED
        return False

    def move_to(self, next_: ConsentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.version) + self.cost, 2)

    def copy(self) -> ConsentRequest:
        return ConsentRequest(
            code=self.code,
            label=self.label,
            version=self.version,
            cost=self.cost,
            expires_at=self.expires_at,
            channel=self.channel,
            score=self.score,
            floor_value=self.floor_value,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_consent_request(code: str, label: str) -> ConsentRequest:
    """Starts a consent request in status draft."""
    return ConsentRequest(
        code=code,
        label=label,
        version=0,
        cost=0.0,
        expires_at=0,
        channel="",
        score=0.0,
        floor_value=0.0,
        checksum="",
        status=ConsentRequestStatus.DRAFT,
    )


class ConsentRequestStore(Protocol):
    """Keeps consent requests by code."""

    def find(self, code: str) -> ConsentRequest | None: ...

    def save(self, item: ConsentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentRequest]: ...


@dataclass
class MemoryConsentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentRequest]
    order: list[str]

    def find(self, code: str) -> ConsentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentRequest) -> None:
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

    def list(self) -> list[ConsentRequest]:
        out: list[ConsentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_request_store() -> ConsentRequestStore:
    return MemoryConsentRequestStore(items={}, order=[])


@dataclass
class CachedConsentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentRequestStore
    entries: dict[str, ConsentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentRequest]:
        return self.inner.list()


def new_cached_consent_request_store(
    inner: MemoryConsentRequestStore,
    ttl: int,
    clock: Clock,
) -> ConsentRequestStore:
    return CachedConsentRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentRequestQuery:
    """Selects consent requests. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentRequest]) -> list[ConsentRequest]:
        matched: list[ConsentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_requests(store: ConsentRequestStore, query: ConsentRequestQuery) -> list[ConsentRequest]:
    return query.apply(store.list())


class ConsentRequestFactor(Protocol):
    """One step of the consent request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentRequest, value: float) -> float: ...


@dataclass
class ConsentRequestExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ConsentRequest, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapConsentRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConsentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelConsentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ConsentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingConsentRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsentRequestEngine:
    """Runs the consent request steps in order and keeps a trace of each."""

    steps: list[ConsentRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentRequest) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_request_engine() -> ConsentRequestEngine:
    return ConsentRequestEngine(
        steps=[ConsentRequestExpiresAtOffsetAdjuster(weight=1.13), CapConsentRequestAdjuster(cap=21359.0), PercentConsentRequestAdjuster(percent=11.9), MinimumConsentRequestAdjuster(minimum=39.8), ChannelConsentRequestAdjuster(factors={"north": 1.15}), RoundingConsentRequestAdjuster(step=0.1)],
        trace=[],
        floor=2.9,
        ceiling=17793.4,
    )


@dataclass
class ConsentRequestView:
    """How screens and exports show a consent request."""

    code: str
    label: str
    version_text: str
    cost_text: str
    expires_at: str
    channel: str
    score_text: str
    floor_value: str
    checksum: str
    status_label: str


def to_consent_request_view(item: ConsentRequest) -> ConsentRequestView:
    return ConsentRequestView(
        code=item.code,
        label=truncate(item.label, 120),
        version_text=str(item.version),
        cost_text=format(item.cost, ".2f"),
        expires_at=str(item.expires_at),
        channel=item.channel,
        score_text=format(item.score, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_consent_request_views(items: list[ConsentRequest]) -> list[ConsentRequestView]:
    views: list[ConsentRequestView] = []
    for item in items:
        views.append(to_consent_request_view(item))
    return views


def sum_consent_request_view(view: ConsentRequestView) -> float:
    parsed_version = int(view.version_text)
    parsed_cost = float(view.cost_text)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_version) + parsed_cost + float(parsed_expires_at)


def normalize_consent_request_code(code: str) -> str:
    """Puts a consent request code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def consent_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
