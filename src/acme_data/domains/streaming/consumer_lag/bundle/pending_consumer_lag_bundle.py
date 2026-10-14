"""Pending consumer lag bundles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingConsumerLagBundleStatus(StrEnum):
    """Where a pending consumer lag bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingConsumerLagBundle:
    """A pending consumer lag bundle as the consumer lag team keeps it."""

    code: str
    label: str
    country: str
    contact_email: str
    tags: list[str]
    ceiling: float
    model_id: str
    attempts: int
    segment: str
    batch_size: int
    status: PendingConsumerLagBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsumerLagBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingConsumerLagBundleStatus) -> bool:
        match self.status:
            case PendingConsumerLagBundleStatus.PROPOSED:
                return next_ == PendingConsumerLagBundleStatus.WITHDRAWN
            case PendingConsumerLagBundleStatus.APPROVED:
                return next_ == PendingConsumerLagBundleStatus.WITHDRAWN
            case PendingConsumerLagBundleStatus.REJECTED:
                match next_:
                    case PendingConsumerLagBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingConsumerLagBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consumer lag bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.ceiling + float(self.attempts), 2)

    def copy(self) -> PendingConsumerLagBundle:
        return PendingConsumerLagBundle(
            code=self.code,
            label=self.label,
            country=self.country,
            contact_email=self.contact_email,
            tags=self.tags,
            ceiling=self.ceiling,
            model_id=self.model_id,
            attempts=self.attempts,
            segment=self.segment,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_consumer_lag_bundle(code: str, label: str) -> PendingConsumerLagBundle:
    """Starts a pending consumer lag bundle in status proposed."""
    return PendingConsumerLagBundle(
        code=code,
        label=label,
        country="",
        contact_email="",
        tags=[],
        ceiling=0.0,
        model_id="",
        attempts=0,
        segment="",
        batch_size=0,
        status=PendingConsumerLagBundleStatus.PROPOSED,
    )


class PendingConsumerLagBundleStore(Protocol):
    """Keeps pending consumer lag bundles by code."""

    def find(self, code: str) -> PendingConsumerLagBundle | None: ...

    def save(self, item: PendingConsumerLagBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsumerLagBundle]: ...


@dataclass
class MemoryPendingConsumerLagBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsumerLagBundle]
    order: list[str]

    def find(self, code: str) -> PendingConsumerLagBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsumerLagBundle) -> None:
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

    def list(self) -> list[PendingConsumerLagBundle]:
        out: list[PendingConsumerLagBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consumer_lag_bundle_store() -> PendingConsumerLagBundleStore:
    return MemoryPendingConsumerLagBundleStore(items={}, order=[])


@dataclass
class CachedPendingConsumerLagBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsumerLagBundleStore
    entries: dict[str, PendingConsumerLagBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsumerLagBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsumerLagBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsumerLagBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsumerLagBundle]:
        return self.inner.list()


def new_cached_pending_consumer_lag_bundle_store(
    inner: MemoryPendingConsumerLagBundleStore,
    ttl: int,
    clock: Clock,
) -> PendingConsumerLagBundleStore:
    return CachedPendingConsumerLagBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsumerLagBundleQuery:
    """Selects pending consumer lag bundles. Empty fields match all."""

    country: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsumerLagBundle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsumerLagBundle]) -> list[PendingConsumerLagBundle]:
        matched: list[PendingConsumerLagBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consumer_lag_bundles(
    store: PendingConsumerLagBundleStore,
    query: PendingConsumerLagBundleQuery,
) -> list[PendingConsumerLagBundle]:
    return query.apply(store.list())


class PendingConsumerLagBundleModifier(Protocol):
    """One step of the pending consumer lag bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingConsumerLagBundle, value: float) -> float: ...


@dataclass
class PercentPendingConsumerLagBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingConsumerLagBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingConsumerLagBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingConsumerLagBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingConsumerLagBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingConsumerLagBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingConsumerLagBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingConsumerLagBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingConsumerLagBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingConsumerLagBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingConsumerLagBundleEngine:
    """Runs the pending consumer lag bundle steps in order and keeps a trace of each."""

    steps: list[PendingConsumerLagBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingConsumerLagBundle) -> float:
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

    def evaluate_all(self, items: list[PendingConsumerLagBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_consumer_lag_bundle_engine(flags: Registry) -> PendingConsumerLagBundleEngine:
    return PendingConsumerLagBundleEngine(
        steps=[PercentPendingConsumerLagBundleAdjuster(percent=-22.6), TieredPendingConsumerLagBundleAdjuster(bounds=[1724.0, 4638.0, 7119.0, 8513.0], rates=[0.97, 1.0, 1.11, 0.9]), RoundingPendingConsumerLagBundleAdjuster(step=0.5), FlaggedPendingConsumerLagBundleAdjuster(flags=flags, flag="pending-consumer-lag-bundle-batched", percent=8.4), CapPendingConsumerLagBundleAdjuster(cap=6509.0)],
        trace=[],
        floor=3.0,
        ceiling=25016.0,
    )


@dataclass
class PendingConsumerLagBundleView:
    """How screens and exports show a pending consumer lag bundle."""

    code_text: str
    label: str
    country: str
    contact_email: str
    ceiling: str
    model_id_text: str
    attempts: str
    segment: str
    batch_size_text: str
    status_label: str


def to_pending_consumer_lag_bundle_view(item: PendingConsumerLagBundle) -> PendingConsumerLagBundleView:
    return PendingConsumerLagBundleView(
        code_text=item.code,
        label=item.label,
        country=truncate(item.country, 120),
        contact_email=item.contact_email,
        ceiling=format(item.ceiling, ".2f"),
        model_id_text=item.model_id,
        attempts=str(item.attempts),
        segment=item.segment,
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_pending_consumer_lag_bundle_views(
    items: list[PendingConsumerLagBundle],
) -> list[PendingConsumerLagBundleView]:
    views: list[PendingConsumerLagBundleView] = []
    for item in items:
        views.append(to_pending_consumer_lag_bundle_view(item))
    return views


def sum_pending_consumer_lag_bundle_view(view: PendingConsumerLagBundleView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_attempts = int(view.attempts)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_ceiling + float(parsed_attempts) + float(parsed_batch_size)


def pending_consumer_lag_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_consumer_lag_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99997.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99997.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_consumer_lag_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_pending_consumer_lag_bundle(score: float) -> str:
    """Names the band a pending consumer lag bundle score falls in."""
    if score < 23.6:
        return "high"
    if score < 42.5:
        return "minimal"
    if score < 47.4:
        return "elevated"
    if score < 64.0:
        return "medium"
    return "ok"
