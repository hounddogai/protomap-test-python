"""Default guardrail segments: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.budget.global_guardrail_checkpoint import GlobalGuardrailCheckpoint
from acme_data.domains.experimentation.guardrail.budget.guardrail_entry import normalize_guardrail_entry_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultGuardrailSegmentStatus(StrEnum):
    """Where a default guardrail segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultGuardrailSegment:
    """The record of a default guardrail segment and its current status."""

    code: str
    label: str
    margin: float
    dataset_id: str
    discount: float
    retries: int
    freshness_hours: int
    starts_at: int
    revision: int
    ratio: float
    status: DefaultGuardrailSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultGuardrailSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultGuardrailSegmentStatus) -> bool:
        match self.status:
            case DefaultGuardrailSegmentStatus.CREATED:
                match next_:
                    case DefaultGuardrailSegmentStatus.PUBLISHED:
                        return True
                return False
            case DefaultGuardrailSegmentStatus.VALIDATED:
                return next_ == DefaultGuardrailSegmentStatus.PUBLISHED
            case DefaultGuardrailSegmentStatus.PUBLISHED:
                match next_:
                    case DefaultGuardrailSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultGuardrailSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default guardrail segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.discount - float(self.starts_at), 2)

    def copy(self) -> DefaultGuardrailSegment:
        return DefaultGuardrailSegment(
            code=self.code,
            label=self.label,
            margin=self.margin,
            dataset_id=self.dataset_id,
            discount=self.discount,
            retries=self.retries,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            revision=self.revision,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_guardrail_segment(code: str, label: str) -> DefaultGuardrailSegment:
    """Starts a default guardrail segment in status created."""
    return DefaultGuardrailSegment(
        code=code,
        label=label,
        margin=0.0,
        dataset_id="",
        discount=0.0,
        retries=0,
        freshness_hours=0,
        starts_at=0,
        revision=0,
        ratio=0.0,
        status=DefaultGuardrailSegmentStatus.CREATED,
    )


class DefaultGuardrailSegmentStore(Protocol):
    """Keeps default guardrail segments by code."""

    def find(self, code: str) -> DefaultGuardrailSegment | None: ...

    def save(self, item: DefaultGuardrailSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultGuardrailSegment]: ...


@dataclass
class MemoryDefaultGuardrailSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultGuardrailSegment]
    order: list[str]

    def find(self, code: str) -> DefaultGuardrailSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultGuardrailSegment) -> None:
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

    def list(self) -> list[DefaultGuardrailSegment]:
        out: list[DefaultGuardrailSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_guardrail_segment_store() -> DefaultGuardrailSegmentStore:
    return MemoryDefaultGuardrailSegmentStore(items={}, order=[])


@dataclass
class CachedDefaultGuardrailSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultGuardrailSegmentStore
    entries: dict[str, DefaultGuardrailSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultGuardrailSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultGuardrailSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultGuardrailSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultGuardrailSegment]:
        return self.inner.list()


def new_cached_default_guardrail_segment_store(
    inner: MemoryDefaultGuardrailSegmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultGuardrailSegmentStore:
    return CachedDefaultGuardrailSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultGuardrailSegmentQuery:
    """Selects default guardrail segments. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultGuardrailSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultGuardrailSegment]) -> list[DefaultGuardrailSegment]:
        matched: list[DefaultGuardrailSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_guardrail_segments(
    store: DefaultGuardrailSegmentStore,
    query: DefaultGuardrailSegmentQuery,
) -> list[DefaultGuardrailSegment]:
    return query.apply(store.list())


class DefaultGuardrailSegmentModifier(Protocol):
    """One step of the default guardrail segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultGuardrailSegment, value: float) -> float: ...


@dataclass
class RoundingDefaultGuardrailSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultGuardrailSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultGuardrailSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultGuardrailSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultGuardrailSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultGuardrailSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDefaultGuardrailSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultGuardrailSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelDefaultGuardrailSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultGuardrailSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultGuardrailSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultGuardrailSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultGuardrailSegmentEngine:
    """Runs the default guardrail segment steps in order and keeps a trace of each."""

    steps: list[DefaultGuardrailSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultGuardrailSegment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultGuardrailSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_guardrail_segment_engine(flags: Registry) -> DefaultGuardrailSegmentEngine:
    return DefaultGuardrailSegmentEngine(
        steps=[RoundingDefaultGuardrailSegmentAdjuster(step=0.1), FlaggedDefaultGuardrailSegmentAdjuster(flags=flags, flag="default-guardrail-segment-rolling", percent=-2.8), MinimumDefaultGuardrailSegmentAdjuster(minimum=29.5), TieredDefaultGuardrailSegmentAdjuster(bounds=[814.0, 5172.0, 5436.0, 8466.0], rates=[1.05, 0.81, 1.16, 1.01]), LabelDefaultGuardrailSegmentAdjuster(factors={"west": 0.77, "central": 1.15}), PercentDefaultGuardrailSegmentAdjuster(percent=-9.7)],
        trace=[],
        floor=0.5,
        ceiling=88449.6,
    )


@dataclass
class DefaultGuardrailSegmentView:
    """How screens and exports show a default guardrail segment."""

    code_text: str
    label_text: str
    margin_text: str
    dataset_id: str
    discount: str
    retries: str
    freshness_hours: str
    starts_at_text: str
    revision: str
    ratio: str
    status_label: str


def to_default_guardrail_segment_view(item: DefaultGuardrailSegment) -> DefaultGuardrailSegmentView:
    return DefaultGuardrailSegmentView(
        code_text=item.code,
        label_text=item.label,
        margin_text=format(item.margin, ".2f"),
        dataset_id=truncate(item.dataset_id, 120),
        discount=format(item.discount, ".2f"),
        retries=str(item.retries),
        freshness_hours=str(item.freshness_hours),
        starts_at_text=str(item.starts_at),
        revision=str(item.revision),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_guardrail_segment_views(items: list[DefaultGuardrailSegment]) -> list[DefaultGuardrailSegmentView]:
    views: list[DefaultGuardrailSegmentView] = []
    for item in items:
        views.append(to_default_guardrail_segment_view(item))
    return views


def sum_default_guardrail_segment_view(view: DefaultGuardrailSegmentView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_discount = float(view.discount)
    parsed_retries = int(view.retries)
    return parsed_margin + parsed_discount + float(parsed_retries)


def default_guardrail_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_default_guardrail_segment_code(code: str) -> str:
    """Puts a default guardrail segment code in its canonical DGS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DGS-"):
        return clean
    return f"DGS-{clean.replace(' ', '-')}"


def classify_default_guardrail_segment(score: float) -> str:
    """Names the band a default guardrail segment score falls in."""
    if score < 58.9:
        return "ok"
    if score < 68.7:
        return "low"
    if score < 82.8:
        return "medium"
    return "high"


def default_guardrail_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77562.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77562.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_guardrail_checkpoints_for_segment(items: list[GlobalGuardrailCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_default_guardrail_segments_from_checkpoint(
    items: list[GlobalGuardrailCheckpoint],
) -> list[DefaultGuardrailSegment]:
    out: list[DefaultGuardrailSegment] = []
    for item in items:
        derived = new_default_guardrail_segment(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_default_guardrail_segment(item: DefaultGuardrailSegment) -> str:
    return normalize_guardrail_entry_code(item.code)
