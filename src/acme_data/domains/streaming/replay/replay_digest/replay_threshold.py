"""Replay thresholds: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.override_item.global_dead_letter_review import GlobalDeadLetterReview
from acme_data.domains.streaming.dead_letter.override_item.weighted_dead_letter_variance import (
    classify_weighted_dead_letter_variance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayThresholdStatus(StrEnum):
    """Where a replay threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ReplayThreshold:
    """A replay threshold. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    active: bool
    phone: str
    freshness_hours: int
    threshold: float
    capacity: int
    status: ReplayThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayThresholdStatus) -> bool:
        match self.status:
            case ReplayThresholdStatus.REQUESTED:
                return next_ == ReplayThresholdStatus.REVOKED or next_ == ReplayThresholdStatus.EXPIRED
            case ReplayThresholdStatus.GRANTED:
                return next_ == ReplayThresholdStatus.REVOKED
            case ReplayThresholdStatus.REVOKED:
                match next_:
                    case ReplayThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.version) + float(self.capacity), 2)

    def copy(self) -> ReplayThreshold:
        return ReplayThreshold(
            code=self.code,
            label=self.label,
            version=self.version,
            active=self.active,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            threshold=self.threshold,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_threshold(code: str, label: str) -> ReplayThreshold:
    """Starts a replay threshold in status requested."""
    return ReplayThreshold(
        code=code,
        label=label,
        version=0,
        active=False,
        phone="",
        freshness_hours=0,
        threshold=0.0,
        capacity=0,
        status=ReplayThresholdStatus.REQUESTED,
    )


class ReplayThresholdStore(Protocol):
    """Keeps replay thresholds by code."""

    def find(self, code: str) -> ReplayThreshold | None: ...

    def save(self, item: ReplayThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayThreshold]: ...


@dataclass
class MemoryReplayThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayThreshold]
    order: list[str]

    def find(self, code: str) -> ReplayThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayThreshold) -> None:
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

    def list(self) -> list[ReplayThreshold]:
        out: list[ReplayThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_threshold_store() -> ReplayThresholdStore:
    return MemoryReplayThresholdStore(items={}, order=[])


@dataclass
class CachedReplayThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayThresholdStore
    entries: dict[str, ReplayThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayThreshold]:
        return self.inner.list()


def new_cached_replay_threshold_store(
    inner: MemoryReplayThresholdStore,
    ttl: int,
    clock: Clock,
) -> ReplayThresholdStore:
    return CachedReplayThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayThresholdQuery:
    """Selects replay thresholds. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayThreshold]) -> list[ReplayThreshold]:
        matched: list[ReplayThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_thresholds(store: ReplayThresholdStore, query: ReplayThresholdQuery) -> list[ReplayThreshold]:
    return query.apply(store.list())


class ReplayThresholdFactor(Protocol):
    """One step of the replay threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayThreshold, value: float) -> float: ...


@dataclass
class MinimumReplayThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredReplayThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelReplayThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ReplayThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplayThresholdEngine:
    """Runs the replay threshold steps in order and keeps a trace of each."""

    steps: list[ReplayThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ReplayThreshold) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ReplayThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_replay_threshold_engine() -> ReplayThresholdEngine:
    return ReplayThresholdEngine(
        steps=[MinimumReplayThresholdAdjuster(minimum=49.1), TieredReplayThresholdAdjuster(bounds=[5173.0, 9169.0], rates=[0.8, 1.17]), LabelReplayThresholdAdjuster(factors={"online": 0.88, "east": 0.98})],
        trace=[],
        floor=2.5,
        ceiling=82519.8,
    )


@dataclass
class ReplayThresholdView:
    """How screens and exports show a replay threshold."""

    code: str
    label: str
    version: str
    active: str
    phone: str
    freshness_hours: str
    threshold: str
    capacity: str
    status_label: str


def to_replay_threshold_view(item: ReplayThreshold) -> ReplayThresholdView:
    return ReplayThresholdView(
        code=truncate(item.code, 40),
        label=item.label,
        version=str(item.version),
        active=f"{item.active}",
        phone=item.phone,
        freshness_hours=str(item.freshness_hours),
        threshold=format(item.threshold, ".2f"),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_replay_threshold_views(items: list[ReplayThreshold]) -> list[ReplayThresholdView]:
    views: list[ReplayThresholdView] = []
    for item in items:
        views.append(to_replay_threshold_view(item))
    return views


def sum_replay_threshold_view(view: ReplayThresholdView) -> float:
    parsed_version = int(view.version)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_threshold = float(view.threshold)
    return float(parsed_version) + float(parsed_freshness_hours) + parsed_threshold


@dataclass
class ReplayThresholdReport:
    """Totals of replay thresholds by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_replay_threshold_report(title: str, items: list[ReplayThreshold], clock: Clock) -> ReplayThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ReplayThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def replay_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90740.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90740.0:
            break
        spent += amount
        accepted += 1
    return accepted


def replay_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def replay_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_replay_threshold_code(code: str) -> str:
    """Puts a replay threshold code in its canonical RT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RT-"):
        return clean
    return f"RT-{clean.replace(' ', '-')}"


def summarize_global_dead_letter_reviews_for_threshold(items: list[GlobalDeadLetterReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_replay_thresholds_from_review(items: list[GlobalDeadLetterReview]) -> list[ReplayThreshold]:
    out: list[ReplayThreshold] = []
    for item in items:
        derived = new_replay_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_replay_threshold(item: ReplayThreshold) -> str:
    return classify_weighted_dead_letter_variance(item.weighted_load())
