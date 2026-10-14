"""Strict expectation manifests: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictExpectationManifestStatus(StrEnum):
    """Where a strict expectation manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictExpectationManifest:
    """The record of a strict expectation manifest and its current status."""

    code: str
    title: str
    notes: str
    weight: float
    ratio: float
    country: str
    ends_at: int
    phone: str
    duration_minutes: int
    summary: str
    amount: float
    status: StrictExpectationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExpectationManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictExpectationManifestStatus) -> bool:
        match self.status:
            case StrictExpectationManifestStatus.PLANNED:
                return next_ == StrictExpectationManifestStatus.SCHEDULED or next_ == StrictExpectationManifestStatus.IN_PROGRESS
            case StrictExpectationManifestStatus.SCHEDULED:
                match next_:
                    case StrictExpectationManifestStatus.CANCELLED:
                        return True
                return False
            case StrictExpectationManifestStatus.IN_PROGRESS:
                match next_:
                    case StrictExpectationManifestStatus.CANCELLED:
                        return True
                return False
            case StrictExpectationManifestStatus.COMPLETED:
                return next_ == StrictExpectationManifestStatus.CANCELLED
        return False

    def move_to(self, next_: StrictExpectationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict expectation manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'strict expectation manifest'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.duration_minutes) + self.weight, 2)

    def copy(self) -> StrictExpectationManifest:
        return StrictExpectationManifest(
            code=self.code,
            title=self.title,
            notes=self.notes,
            weight=self.weight,
            ratio=self.ratio,
            country=self.country,
            ends_at=self.ends_at,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            summary=self.summary,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_expectation_manifest(code: str, title: str) -> StrictExpectationManifest:
    """Starts a strict expectation manifest in status planned."""
    return StrictExpectationManifest(
        code=code,
        title=title,
        notes="",
        weight=0.0,
        ratio=0.0,
        country="",
        ends_at=0,
        phone="",
        duration_minutes=0,
        summary="",
        amount=0.0,
        status=StrictExpectationManifestStatus.PLANNED,
    )


class StrictExpectationManifestStore(Protocol):
    """Keeps strict expectation manifests by code."""

    def find(self, code: str) -> StrictExpectationManifest | None: ...

    def save(self, item: StrictExpectationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExpectationManifest]: ...


@dataclass
class MemoryStrictExpectationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExpectationManifest]
    order: list[str]

    def find(self, code: str) -> StrictExpectationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExpectationManifest) -> None:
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

    def list(self) -> list[StrictExpectationManifest]:
        out: list[StrictExpectationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_expectation_manifest_store() -> StrictExpectationManifestStore:
    return MemoryStrictExpectationManifestStore(items={}, order=[])


@dataclass
class CachedStrictExpectationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExpectationManifestStore
    entries: dict[str, StrictExpectationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExpectationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExpectationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExpectationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExpectationManifest]:
        return self.inner.list()


def new_cached_strict_expectation_manifest_store(
    inner: MemoryStrictExpectationManifestStore,
    ttl: int,
    clock: Clock,
) -> StrictExpectationManifestStore:
    return CachedStrictExpectationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExpectationManifestQuery:
    """Selects strict expectation manifests. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExpectationManifest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExpectationManifest]) -> list[StrictExpectationManifest]:
        matched: list[StrictExpectationManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_expectation_manifests(
    store: StrictExpectationManifestStore,
    query: StrictExpectationManifestQuery,
) -> list[StrictExpectationManifest]:
    return query.apply(store.list())


class StrictExpectationManifestAdjuster(Protocol):
    """One step of the strict expectation manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExpectationManifest, value: float) -> float: ...


@dataclass
class CapStrictExpectationManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictExpectationManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictExpectationManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictExpectationManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictExpectationManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictExpectationManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictExpectationManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictExpectationManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictExpectationManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictExpectationManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictExpectationManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictExpectationManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictExpectationManifestEngine:
    """Runs the strict expectation manifest steps in order and keeps a trace of each."""

    steps: list[StrictExpectationManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictExpectationManifest) -> float:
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

    def evaluate_all(self, items: list[StrictExpectationManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_expectation_manifest_engine(flags: Registry) -> StrictExpectationManifestEngine:
    return StrictExpectationManifestEngine(
        steps=[CapStrictExpectationManifestAdjuster(cap=28622.0), PercentStrictExpectationManifestAdjuster(percent=-15.6), RoundingStrictExpectationManifestAdjuster(step=1.0), FlaggedStrictExpectationManifestAdjuster(flags=flags, flag="strict-expectation-manifest-regional", percent=-6.7), TieredStrictExpectationManifestAdjuster(bounds=[7744.0, 8260.0], rates=[1.07, 0.84]), MinimumStrictExpectationManifestAdjuster(minimum=4.3)],
        trace=[],
        floor=1.7,
        ceiling=22591.9,
    )


@dataclass
class StrictExpectationManifestView:
    """How screens and exports show a strict expectation manifest."""

    code: str
    title: str
    notes: str
    weight: str
    ratio: str
    country: str
    ends_at_text: str
    phone_text: str
    duration_minutes: str
    summary: str
    amount: str
    status_label: str


def to_strict_expectation_manifest_view(item: StrictExpectationManifest) -> StrictExpectationManifestView:
    return StrictExpectationManifestView(
        code=item.code,
        title=item.title,
        notes=item.notes,
        weight=format(item.weight, ".2f"),
        ratio=format(item.ratio, ".2f"),
        country=truncate(item.country, 64),
        ends_at_text=str(item.ends_at),
        phone_text=truncate(item.phone, 40),
        duration_minutes=str(item.duration_minutes),
        summary=item.summary,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_expectation_manifest_views(
    items: list[StrictExpectationManifest],
) -> list[StrictExpectationManifestView]:
    views: list[StrictExpectationManifestView] = []
    for item in items:
        views.append(to_strict_expectation_manifest_view(item))
    return views


def sum_strict_expectation_manifest_view(view: StrictExpectationManifestView) -> float:
    parsed_weight = float(view.weight)
    parsed_ratio = float(view.ratio)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_weight + parsed_ratio + float(parsed_ends_at)


@dataclass
class StrictExpectationManifestReport:
    """Totals of strict expectation manifests by country."""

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


def build_strict_expectation_manifest_report(
    title: str,
    items: list[StrictExpectationManifest],
    clock: Clock,
) -> StrictExpectationManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictExpectationManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_strict_expectation_manifest(score: float) -> str:
    """Names the band a strict expectation manifest score falls in."""
    if score < 49.1:
        return "watch"
    if score < 84.7:
        return "minimal"
    return "elevated"


def strict_expectation_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 769.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 769.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_expectation_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-expectation-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
