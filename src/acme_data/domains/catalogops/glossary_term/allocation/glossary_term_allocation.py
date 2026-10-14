"""Glossary term allocations: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlossaryTermAllocationStatus(StrEnum):
    """Where a glossary term allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlossaryTermAllocation:
    """One glossary term allocation, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    timezone: str
    score: float
    margin: float
    floor_value: float
    tags: list[str]
    maximum: float
    model_id: str
    watermark: int
    status: GlossaryTermAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermAllocationStatus) -> bool:
        match self.status:
            case GlossaryTermAllocationStatus.PROPOSED:
                match next_:
                    case GlossaryTermAllocationStatus.REJECTED:
                        return True
                return False
            case GlossaryTermAllocationStatus.APPROVED:
                return next_ == GlossaryTermAllocationStatus.REJECTED or next_ == GlossaryTermAllocationStatus.WITHDRAWN
            case GlossaryTermAllocationStatus.REJECTED:
                return next_ == GlossaryTermAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlossaryTermAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.maximum + self.score, 2)

    def copy(self) -> GlossaryTermAllocation:
        return GlossaryTermAllocation(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            timezone=self.timezone,
            score=self.score,
            margin=self.margin,
            floor_value=self.floor_value,
            tags=self.tags,
            maximum=self.maximum,
            model_id=self.model_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_allocation(code: str, name: str) -> GlossaryTermAllocation:
    """Starts a glossary term allocation in status proposed."""
    return GlossaryTermAllocation(
        code=code,
        name=name,
        feature_name="",
        timezone="",
        score=0.0,
        margin=0.0,
        floor_value=0.0,
        tags=[],
        maximum=0.0,
        model_id="",
        watermark=0,
        status=GlossaryTermAllocationStatus.PROPOSED,
    )


class GlossaryTermAllocationStore(Protocol):
    """Keeps glossary term allocations by code."""

    def find(self, code: str) -> GlossaryTermAllocation | None: ...

    def save(self, item: GlossaryTermAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermAllocation]: ...


@dataclass
class MemoryGlossaryTermAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermAllocation]
    order: list[str]

    def find(self, code: str) -> GlossaryTermAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermAllocation) -> None:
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

    def list(self) -> list[GlossaryTermAllocation]:
        out: list[GlossaryTermAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_allocation_store() -> GlossaryTermAllocationStore:
    return MemoryGlossaryTermAllocationStore(items={}, order=[])


@dataclass
class CachedGlossaryTermAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermAllocationStore
    entries: dict[str, GlossaryTermAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermAllocation]:
        return self.inner.list()


def new_cached_glossary_term_allocation_store(
    inner: MemoryGlossaryTermAllocationStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermAllocationStore:
    return CachedGlossaryTermAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermAllocationQuery:
    """Selects glossary term allocations. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermAllocation]) -> list[GlossaryTermAllocation]:
        matched: list[GlossaryTermAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_allocations(
    store: GlossaryTermAllocationStore,
    query: GlossaryTermAllocationQuery,
) -> list[GlossaryTermAllocation]:
    return query.apply(store.list())


class GlossaryTermAllocationStep(Protocol):
    """One step of the glossary term allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermAllocation, value: float) -> float: ...


@dataclass
class CapGlossaryTermAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermAllocationWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: GlossaryTermAllocation, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class TieredGlossaryTermAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlossaryTermAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameGlossaryTermAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlossaryTermAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermAllocationEngine:
    """Runs the glossary term allocation steps in order and keeps a trace of each."""

    steps: list[GlossaryTermAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlossaryTermAllocation) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_glossary_term_allocation_engine(flags: Registry) -> GlossaryTermAllocationEngine:
    return GlossaryTermAllocationEngine(
        steps=[CapGlossaryTermAllocationAdjuster(cap=49867.0), FlaggedGlossaryTermAllocationAdjuster(flags=flags, flag="glossary-term-allocation-default", percent=8.3), GlossaryTermAllocationWatermarkOffsetAdjuster(weight=0.96), TieredGlossaryTermAllocationAdjuster(bounds=[3650.0, 5644.0], rates=[0.91, 1.08]), RoundingGlossaryTermAllocationAdjuster(step=1.0), NameGlossaryTermAllocationAdjuster(factors={"retail": 1.26, "online": 0.9, "east": 1.13})],
        trace=[],
        floor=3.3,
        ceiling=1556.0,
    )


@dataclass
class GlossaryTermAllocationView:
    """How screens and exports show a glossary term allocation."""

    code_text: str
    name: str
    feature_name: str
    timezone: str
    score_text: str
    margin_text: str
    floor_value: str
    maximum: str
    model_id: str
    watermark: str
    status_label: str


def to_glossary_term_allocation_view(item: GlossaryTermAllocation) -> GlossaryTermAllocationView:
    return GlossaryTermAllocationView(
        code_text=item.code,
        name=truncate(item.name, 80),
        feature_name=item.feature_name,
        timezone=item.timezone,
        score_text=format(item.score, ".2f"),
        margin_text=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        maximum=format(item.maximum, ".2f"),
        model_id=item.model_id,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_allocation_views(items: list[GlossaryTermAllocation]) -> list[GlossaryTermAllocationView]:
    views: list[GlossaryTermAllocationView] = []
    for item in items:
        views.append(to_glossary_term_allocation_view(item))
    return views


def sum_glossary_term_allocation_view(view: GlossaryTermAllocationView) -> float:
    parsed_score = float(view.score_text)
    parsed_margin = float(view.margin_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_score + parsed_margin + parsed_floor_value


def glossary_term_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def glossary_term_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76139.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76139.0:
            break
        spent += amount
        accepted += 1
    return accepted
