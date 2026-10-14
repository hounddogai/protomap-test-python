"""Legacy guardrail groups: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyGuardrailGroupStatus(StrEnum):
    """Where a legacy guardrail group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyGuardrailGroup:
    """The record of a legacy guardrail group and its current status."""

    code: str
    name: str
    drift: float
    source: str
    summary: str
    expires_at: int
    minimum: float
    duration_minutes: int
    status: LegacyGuardrailGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGuardrailGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyGuardrailGroupStatus) -> bool:
        match self.status:
            case LegacyGuardrailGroupStatus.NEW:
                return next_ == LegacyGuardrailGroupStatus.RUNNING
            case LegacyGuardrailGroupStatus.QUEUED:
                return next_ == LegacyGuardrailGroupStatus.FAILED
            case LegacyGuardrailGroupStatus.RUNNING:
                return next_ == LegacyGuardrailGroupStatus.DONE or next_ == LegacyGuardrailGroupStatus.FAILED
            case LegacyGuardrailGroupStatus.DONE:
                return next_ == LegacyGuardrailGroupStatus.FAILED
        return False

    def move_to(self, next_: LegacyGuardrailGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy guardrail group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(self.drift + float(self.expires_at), 2)

    def copy(self) -> LegacyGuardrailGroup:
        return LegacyGuardrailGroup(
            code=self.code,
            name=self.name,
            drift=self.drift,
            source=self.source,
            summary=self.summary,
            expires_at=self.expires_at,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_guardrail_group(code: str, name: str) -> LegacyGuardrailGroup:
    """Starts a legacy guardrail group in status new."""
    return LegacyGuardrailGroup(
        code=code,
        name=name,
        drift=0.0,
        source="",
        summary="",
        expires_at=0,
        minimum=0.0,
        duration_minutes=0,
        status=LegacyGuardrailGroupStatus.NEW,
    )


class LegacyGuardrailGroupStore(Protocol):
    """Keeps legacy guardrail groups by code."""

    def find(self, code: str) -> LegacyGuardrailGroup | None: ...

    def save(self, item: LegacyGuardrailGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGuardrailGroup]: ...


@dataclass
class MemoryLegacyGuardrailGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGuardrailGroup]
    order: list[str]

    def find(self, code: str) -> LegacyGuardrailGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGuardrailGroup) -> None:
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

    def list(self) -> list[LegacyGuardrailGroup]:
        out: list[LegacyGuardrailGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_guardrail_group_store() -> LegacyGuardrailGroupStore:
    return MemoryLegacyGuardrailGroupStore(items={}, order=[])


@dataclass
class CachedLegacyGuardrailGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGuardrailGroupStore
    entries: dict[str, LegacyGuardrailGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGuardrailGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGuardrailGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGuardrailGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGuardrailGroup]:
        return self.inner.list()


def new_cached_legacy_guardrail_group_store(
    inner: MemoryLegacyGuardrailGroupStore,
    ttl: int,
    clock: Clock,
) -> LegacyGuardrailGroupStore:
    return CachedLegacyGuardrailGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGuardrailGroupQuery:
    """Selects legacy guardrail groups. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGuardrailGroup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGuardrailGroup]) -> list[LegacyGuardrailGroup]:
        matched: list[LegacyGuardrailGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_guardrail_groups(
    store: LegacyGuardrailGroupStore,
    query: LegacyGuardrailGroupQuery,
) -> list[LegacyGuardrailGroup]:
    return query.apply(store.list())


class LegacyGuardrailGroupStep(Protocol):
    """One step of the legacy guardrail group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyGuardrailGroup, value: float) -> float: ...


@dataclass
class LegacyGuardrailGroupDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: LegacyGuardrailGroup, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumLegacyGuardrailGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyGuardrailGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyGuardrailGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyGuardrailGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyGuardrailGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyGuardrailGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyGuardrailGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyGuardrailGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyGuardrailGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyGuardrailGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyGuardrailGroupEngine:
    """Runs the legacy guardrail group steps in order and keeps a trace of each."""

    steps: list[LegacyGuardrailGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyGuardrailGroup) -> float:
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

    def evaluate_all(self, items: list[LegacyGuardrailGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_guardrail_group_engine(flags: Registry) -> LegacyGuardrailGroupEngine:
    return LegacyGuardrailGroupEngine(
        steps=[LegacyGuardrailGroupDurationMinutesOffsetAdjuster(weight=0.11), MinimumLegacyGuardrailGroupAdjuster(minimum=8.4), PercentLegacyGuardrailGroupAdjuster(percent=-11.6), FlaggedLegacyGuardrailGroupAdjuster(flags=flags, flag="legacy-guardrail-group-batched", percent=-7.9), TieredLegacyGuardrailGroupAdjuster(bounds=[5205.0, 8402.0], rates=[0.86, 0.93]), RoundingLegacyGuardrailGroupAdjuster(step=5.0)],
        trace=[],
        floor=0.3,
        ceiling=40669.5,
    )


@dataclass
class LegacyGuardrailGroupView:
    """How screens and exports show a legacy guardrail group."""

    code: str
    name: str
    drift_text: str
    source_text: str
    summary: str
    expires_at: str
    minimum: str
    duration_minutes_text: str
    status_label: str


def to_legacy_guardrail_group_view(item: LegacyGuardrailGroup) -> LegacyGuardrailGroupView:
    return LegacyGuardrailGroupView(
        code=item.code,
        name=truncate(item.name, 80),
        drift_text=format(item.drift, ".2f"),
        source_text=item.source,
        summary=item.summary,
        expires_at=str(item.expires_at),
        minimum=format(item.minimum, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_guardrail_group_views(items: list[LegacyGuardrailGroup]) -> list[LegacyGuardrailGroupView]:
    views: list[LegacyGuardrailGroupView] = []
    for item in items:
        views.append(to_legacy_guardrail_group_view(item))
    return views


def sum_legacy_guardrail_group_view(view: LegacyGuardrailGroupView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_expires_at = int(view.expires_at)
    parsed_minimum = float(view.minimum)
    return parsed_drift + float(parsed_expires_at) + parsed_minimum


@dataclass
class LegacyGuardrailGroupReport:
    """Totals of legacy guardrail groups by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_legacy_guardrail_group_report(
    title: str,
    items: list[LegacyGuardrailGroup],
    clock: Clock,
) -> LegacyGuardrailGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return LegacyGuardrailGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_guardrail_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_legacy_guardrail_group_code(code: str) -> str:
    """Puts a legacy guardrail group code in its canonical LGG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGG-"):
        return clean
    return f"LGG-{clean.replace(' ', '-')}"


def classify_legacy_guardrail_group(score: float) -> str:
    """Names the band a legacy guardrail group score falls in."""
    if score < 47.2:
        return "minimal"
    if score < 77.2:
        return "elevated"
    if score < 92.7:
        return "low"
    return "high"


def legacy_guardrail_group_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
