"""Variant scores: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class VariantScoreStatus(StrEnum):
    """Where a variant score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class VariantScore:
    """The record of a variant score and its current status."""

    code: str
    name: str
    null_ratio: float
    retries: int
    ratio: float
    tags: list[str]
    segment: str
    unit: str
    status: VariantScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: VariantScoreStatus) -> bool:
        match self.status:
            case VariantScoreStatus.OPEN:
                match next_:
                    case VariantScoreStatus.REOPENED:
                        return True
                return False
            case VariantScoreStatus.IN_REVIEW:
                match next_:
                    case VariantScoreStatus.RESOLVED:
                        return True
                return False
            case VariantScoreStatus.RESOLVED:
                match next_:
                    case VariantScoreStatus.REOPENED | VariantScoreStatus.ARCHIVED:
                        return True
                return False
            case VariantScoreStatus.REOPENED:
                return next_ == VariantScoreStatus.ARCHIVED
        return False

    def move_to(self, next_: VariantScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.null_ratio + float(self.retries), 2)

    def copy(self) -> VariantScore:
        return VariantScore(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            retries=self.retries,
            ratio=self.ratio,
            tags=self.tags,
            segment=self.segment,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_variant_score(code: str, name: str) -> VariantScore:
    """Starts a variant score in status open."""
    return VariantScore(
        code=code,
        name=name,
        null_ratio=0.0,
        retries=0,
        ratio=0.0,
        tags=[],
        segment="",
        unit="",
        status=VariantScoreStatus.OPEN,
    )


class VariantScoreStore(Protocol):
    """Keeps variant scores by code."""

    def find(self, code: str) -> VariantScore | None: ...

    def save(self, item: VariantScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantScore]: ...


@dataclass
class MemoryVariantScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantScore]
    order: list[str]

    def find(self, code: str) -> VariantScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantScore) -> None:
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

    def list(self) -> list[VariantScore]:
        out: list[VariantScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_score_store() -> VariantScoreStore:
    return MemoryVariantScoreStore(items={}, order=[])


@dataclass
class CachedVariantScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantScoreStore
    entries: dict[str, VariantScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantScore]:
        return self.inner.list()


def new_cached_variant_score_store(inner: MemoryVariantScoreStore, ttl: int, clock: Clock) -> VariantScoreStore:
    return CachedVariantScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantScoreQuery:
    """Selects variant scores. Empty fields match all."""

    segment: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantScore) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantScore]) -> list[VariantScore]:
        matched: list[VariantScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_scores(store: VariantScoreStore, query: VariantScoreQuery) -> list[VariantScore]:
    return query.apply(store.list())


class VariantScoreModifier(Protocol):
    """One step of the variant score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantScore, value: float) -> float: ...


@dataclass
class RoundingVariantScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapVariantScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredVariantScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumVariantScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentVariantScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantScoreEngine:
    """Runs the variant score steps in order and keeps a trace of each."""

    steps: list[VariantScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: VariantScore) -> float:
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

    def evaluate_all(self, items: list[VariantScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_variant_score_engine() -> VariantScoreEngine:
    return VariantScoreEngine(
        steps=[RoundingVariantScoreAdjuster(step=0.1), CapVariantScoreAdjuster(cap=28858.0), TieredVariantScoreAdjuster(bounds=[5490.0, 8347.0, 9228.0], rates=[0.91, 0.88, 0.98]), MinimumVariantScoreAdjuster(minimum=27.1), PercentVariantScoreAdjuster(percent=-6.8)],
        trace=[],
        floor=0.6,
        ceiling=68668.0,
    )


def classify_variant_score(score: float) -> str:
    """Names the band a variant score score falls in."""
    if score < 2.5:
        return "elevated"
    if score < 90.7:
        return "high"
    return "low"


def merge_variant_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_variant_score_code(code: str) -> str:
    """Puts a variant score code in its canonical VS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VS-"):
        return clean
    return f"VS-{clean.replace(' ', '-')}"


def variant_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
