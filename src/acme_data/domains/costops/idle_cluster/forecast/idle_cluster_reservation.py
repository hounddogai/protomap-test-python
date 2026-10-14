"""Idle cluster reservations: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.tier_metric.batched_storage_tier_manifest import (
    BatchedStorageTierManifest,
)
from acme_data.domains.costops.storage_tier.tier_metric.default_storage_tier_draft import (
    classify_default_storage_tier_draft,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterReservationStatus(StrEnum):
    """Where a idle cluster reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IdleClusterReservation:
    """A idle cluster reservation. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    version: int
    created_at: int
    window_days: int
    minimum: float
    status: IdleClusterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterReservationStatus) -> bool:
        match self.status:
            case IdleClusterReservationStatus.IDLE:
                match next_:
                    case IdleClusterReservationStatus.STOPPED:
                        return True
                return False
            case IdleClusterReservationStatus.WARMING:
                return next_ == IdleClusterReservationStatus.READY or next_ == IdleClusterReservationStatus.STOPPED
            case IdleClusterReservationStatus.READY:
                match next_:
                    case IdleClusterReservationStatus.DRAINING | IdleClusterReservationStatus.STOPPED:
                        return True
                return False
            case IdleClusterReservationStatus.DRAINING:
                match next_:
                    case IdleClusterReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.window_days) - float(self.version), 2)

    def copy(self) -> IdleClusterReservation:
        return IdleClusterReservation(
            code=self.code,
            title=self.title,
            limit=self.limit,
            version=self.version,
            created_at=self.created_at,
            window_days=self.window_days,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_reservation(code: str, title: str) -> IdleClusterReservation:
    """Starts a idle cluster reservation in status idle."""
    return IdleClusterReservation(
        code=code,
        title=title,
        limit=0,
        version=0,
        created_at=0,
        window_days=0,
        minimum=0.0,
        status=IdleClusterReservationStatus.IDLE,
    )


class IdleClusterReservationRule(Protocol):
    """A rule a idle cluster reservation must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterReservation) -> list[str]: ...


@dataclass
class IdleClusterReservationTitleLengthRule:
    max_length: int

    def check(self, item: IdleClusterReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterReservationVersionRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterReservation) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterReservationRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterReservationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterReservation) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterReservationValidator:
    """Runs every rule of a idle cluster reservation."""

    rules: list[IdleClusterReservationRule]

    def validate(self, item: IdleClusterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_reservation_validator() -> IdleClusterReservationValidator:
    return IdleClusterReservationValidator(
        rules=[IdleClusterReservationTitleLengthRule(max_length=1000), IdleClusterReservationVersionRangeRule(min=32, max=3600), IdleClusterReservationRequiredCodeRule(message="idle cluster reservation needs an entry"), IdleClusterReservationWindowDaysRangeRule(min=1000, max=1000)],
    )


class IdleClusterReservationStore(Protocol):
    """Keeps idle cluster reservations by code."""

    def find(self, code: str) -> IdleClusterReservation | None: ...

    def save(self, item: IdleClusterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterReservation]: ...


@dataclass
class MemoryIdleClusterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterReservation]
    order: list[str]

    def find(self, code: str) -> IdleClusterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterReservation) -> None:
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

    def list(self) -> list[IdleClusterReservation]:
        out: list[IdleClusterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_reservation_store() -> IdleClusterReservationStore:
    return MemoryIdleClusterReservationStore(items={}, order=[])


@dataclass
class CachedIdleClusterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterReservationStore
    entries: dict[str, IdleClusterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterReservation]:
        return self.inner.list()


def new_cached_idle_cluster_reservation_store(
    inner: MemoryIdleClusterReservationStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterReservationStore:
    return CachedIdleClusterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterReservationQuery:
    """Selects idle cluster reservations. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterReservation]) -> list[IdleClusterReservation]:
        matched: list[IdleClusterReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_reservations(
    store: IdleClusterReservationStore,
    query: IdleClusterReservationQuery,
) -> list[IdleClusterReservation]:
    return query.apply(store.list())


class IdleClusterReservationAdjuster(Protocol):
    """One step of the idle cluster reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterReservation, value: float) -> float: ...


@dataclass
class CapIdleClusterReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class IdleClusterReservationLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: IdleClusterReservation, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentIdleClusterReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIdleClusterReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingIdleClusterReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleIdleClusterReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: IdleClusterReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IdleClusterReservationEngine:
    """Runs the idle cluster reservation steps in order and keeps a trace of each."""

    steps: list[IdleClusterReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterReservation) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_reservation_engine() -> IdleClusterReservationEngine:
    return IdleClusterReservationEngine(
        steps=[CapIdleClusterReservationAdjuster(cap=7079.0), IdleClusterReservationLimitOffsetAdjuster(weight=1.2), PercentIdleClusterReservationAdjuster(percent=9.9), TieredIdleClusterReservationAdjuster(bounds=[2121.0, 7867.0], rates=[0.84, 1.08]), RoundingIdleClusterReservationAdjuster(step=5.0), TitleIdleClusterReservationAdjuster(factors={"retail": 1.28})],
        trace=[],
        floor=4.1,
        ceiling=80027.4,
    )


@dataclass
class IdleClusterReservationView:
    """How screens and exports show a idle cluster reservation."""

    code: str
    title_text: str
    limit: str
    version: str
    created_at: str
    window_days: str
    minimum: str
    status_label: str


def to_idle_cluster_reservation_view(item: IdleClusterReservation) -> IdleClusterReservationView:
    return IdleClusterReservationView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 80),
        limit=str(item.limit),
        version=str(item.version),
        created_at=str(item.created_at),
        window_days=str(item.window_days),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_reservation_views(items: list[IdleClusterReservation]) -> list[IdleClusterReservationView]:
    views: list[IdleClusterReservationView] = []
    for item in items:
        views.append(to_idle_cluster_reservation_view(item))
    return views


def sum_idle_cluster_reservation_view(view: IdleClusterReservationView) -> float:
    parsed_limit = int(view.limit)
    parsed_version = int(view.version)
    parsed_created_at = int(view.created_at)
    return float(parsed_limit) + float(parsed_version) + float(parsed_created_at)


def classify_idle_cluster_reservation(score: float) -> str:
    """Names the band a idle cluster reservation score falls in."""
    if score < 8.8:
        return "minimal"
    if score < 48.8:
        return "low"
    return "high"


def idle_cluster_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def idle_cluster_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89525.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89525.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_idle_cluster_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_storage_tier_manifests_for_reservation(
    items: list[BatchedStorageTierManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_idle_cluster_reservations_from_manifest(
    items: list[BatchedStorageTierManifest],
) -> list[IdleClusterReservation]:
    out: list[IdleClusterReservation] = []
    for item in items:
        derived = new_idle_cluster_reservation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_idle_cluster_reservation(item: IdleClusterReservation) -> str:
    return classify_default_storage_tier_draft(item.weighted_exposure())
