"""Consumer lag drafts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ConsumerLagDraftStatus(StrEnum):
    """Where a consumer lag draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConsumerLagDraft:
    """A consumer lag draft as the consumer lag team keeps it."""

    code: str
    name: str
    contact_email: str
    grace_days: int
    updated_at: int
    status: ConsumerLagDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagDraftStatus) -> bool:
        match self.status:
            case ConsumerLagDraftStatus.REQUESTED:
                return next_ == ConsumerLagDraftStatus.GRANTED or next_ == ConsumerLagDraftStatus.REVOKED
            case ConsumerLagDraftStatus.GRANTED:
                match next_:
                    case ConsumerLagDraftStatus.REVOKED | ConsumerLagDraftStatus.EXPIRED:
                        return True
                return False
            case ConsumerLagDraftStatus.REVOKED:
                match next_:
                    case ConsumerLagDraftStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) - float(self.updated_at), 2)

    def copy(self) -> ConsumerLagDraft:
        return ConsumerLagDraft(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_draft(code: str, name: str) -> ConsumerLagDraft:
    """Starts a consumer lag draft in status requested."""
    return ConsumerLagDraft(
        code=code,
        name=name,
        contact_email="",
        grace_days=0,
        updated_at=0,
        status=ConsumerLagDraftStatus.REQUESTED,
    )


class ConsumerLagDraftStore(Protocol):
    """Keeps consumer lag drafts by code."""

    def find(self, code: str) -> ConsumerLagDraft | None: ...

    def save(self, item: ConsumerLagDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagDraft]: ...


@dataclass
class MemoryConsumerLagDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagDraft]
    order: list[str]

    def find(self, code: str) -> ConsumerLagDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagDraft) -> None:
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

    def list(self) -> list[ConsumerLagDraft]:
        out: list[ConsumerLagDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_draft_store() -> ConsumerLagDraftStore:
    return MemoryConsumerLagDraftStore(items={}, order=[])


@dataclass
class CachedConsumerLagDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagDraftStore
    entries: dict[str, ConsumerLagDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagDraft]:
        return self.inner.list()


def new_cached_consumer_lag_draft_store(
    inner: MemoryConsumerLagDraftStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagDraftStore:
    return CachedConsumerLagDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagDraftQuery:
    """Selects consumer lag drafts. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagDraft]) -> list[ConsumerLagDraft]:
        matched: list[ConsumerLagDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_drafts(store: ConsumerLagDraftStore, query: ConsumerLagDraftQuery) -> list[ConsumerLagDraft]:
    return query.apply(store.list())


class ConsumerLagDraftFactor(Protocol):
    """One step of the consumer lag draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagDraft, value: float) -> float: ...


@dataclass
class TieredConsumerLagDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedConsumerLagDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagDraftGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ConsumerLagDraft, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class NameConsumerLagDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConsumerLagDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagDraftEngine:
    """Runs the consumer lag draft steps in order and keeps a trace of each."""

    steps: list[ConsumerLagDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagDraft) -> float:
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

    def evaluate_all(self, items: list[ConsumerLagDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_draft_engine(flags: Registry) -> ConsumerLagDraftEngine:
    return ConsumerLagDraftEngine(
        steps=[TieredConsumerLagDraftAdjuster(bounds=[397.0, 6438.0, 7209.0, 8858.0], rates=[0.99, 0.89, 1.18, 0.99]), FlaggedConsumerLagDraftAdjuster(flags=flags, flag="consumer-lag-draft-legacy", percent=0.6), ConsumerLagDraftGraceDaysOffsetAdjuster(weight=1.14), NameConsumerLagDraftAdjuster(factors={"online": 1.21, "central": 1.39})],
        trace=[],
        floor=3.9,
        ceiling=61389.9,
    )


@dataclass
class ConsumerLagDraftView:
    """How screens and exports show a consumer lag draft."""

    code: str
    name_text: str
    contact_email: str
    grace_days_text: str
    updated_at: str
    status_label: str


def to_consumer_lag_draft_view(item: ConsumerLagDraft) -> ConsumerLagDraftView:
    return ConsumerLagDraftView(
        code=item.code,
        name_text=truncate(item.name, 40),
        contact_email=truncate(item.contact_email, 120),
        grace_days_text=str(item.grace_days),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_draft_views(items: list[ConsumerLagDraft]) -> list[ConsumerLagDraftView]:
    views: list[ConsumerLagDraftView] = []
    for item in items:
        views.append(to_consumer_lag_draft_view(item))
    return views


def sum_consumer_lag_draft_view(view: ConsumerLagDraftView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_grace_days) + float(parsed_updated_at)


def consumer_lag_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_consumer_lag_draft_code(code: str) -> str:
    """Puts a consumer lag draft code in its canonical CLD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLD-"):
        return clean
    return f"CLD-{clean.replace(' ', '-')}"


def consumer_lag_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59846.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59846.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_consumer_lag_draft(score: float) -> str:
    """Names the band a consumer lag draft score falls in."""
    if score < 2.2:
        return "ok"
    if score < 34.1:
        return "medium"
    return "critical"
