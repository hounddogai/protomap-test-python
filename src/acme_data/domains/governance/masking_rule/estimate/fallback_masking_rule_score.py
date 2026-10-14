"""Fallback masking rule scores: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackMaskingRuleScoreStatus(StrEnum):
    """Where a fallback masking rule score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackMaskingRuleScore:
    """The record of a fallback masking rule score and its current status."""

    code: str
    name: str
    weight: float
    tags: list[str]
    category: str
    summary: str
    status: FallbackMaskingRuleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMaskingRuleScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackMaskingRuleScoreStatus) -> bool:
        match self.status:
            case FallbackMaskingRuleScoreStatus.OPEN:
                return next_ == FallbackMaskingRuleScoreStatus.ARCHIVED
            case FallbackMaskingRuleScoreStatus.IN_REVIEW:
                match next_:
                    case FallbackMaskingRuleScoreStatus.RESOLVED | FallbackMaskingRuleScoreStatus.ARCHIVED:
                        return True
                return False
            case FallbackMaskingRuleScoreStatus.RESOLVED:
                return next_ == FallbackMaskingRuleScoreStatus.REOPENED or next_ == FallbackMaskingRuleScoreStatus.ARCHIVED
            case FallbackMaskingRuleScoreStatus.REOPENED:
                return next_ == FallbackMaskingRuleScoreStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackMaskingRuleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback masking rule score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> FallbackMaskingRuleScore:
        return FallbackMaskingRuleScore(
            code=self.code,
            name=self.name,
            weight=self.weight,
            tags=self.tags,
            category=self.category,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_masking_rule_score(code: str, name: str) -> FallbackMaskingRuleScore:
    """Starts a fallback masking rule score in status open."""
    return FallbackMaskingRuleScore(
        code=code,
        name=name,
        weight=0.0,
        tags=[],
        category="",
        summary="",
        status=FallbackMaskingRuleScoreStatus.OPEN,
    )


class FallbackMaskingRuleScoreStore(Protocol):
    """Keeps fallback masking rule scores by code."""

    def find(self, code: str) -> FallbackMaskingRuleScore | None: ...

    def save(self, item: FallbackMaskingRuleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMaskingRuleScore]: ...


@dataclass
class MemoryFallbackMaskingRuleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMaskingRuleScore]
    order: list[str]

    def find(self, code: str) -> FallbackMaskingRuleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMaskingRuleScore) -> None:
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

    def list(self) -> list[FallbackMaskingRuleScore]:
        out: list[FallbackMaskingRuleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_masking_rule_score_store() -> FallbackMaskingRuleScoreStore:
    return MemoryFallbackMaskingRuleScoreStore(items={}, order=[])


@dataclass
class CachedFallbackMaskingRuleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMaskingRuleScoreStore
    entries: dict[str, FallbackMaskingRuleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMaskingRuleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMaskingRuleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMaskingRuleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMaskingRuleScore]:
        return self.inner.list()


def new_cached_fallback_masking_rule_score_store(
    inner: MemoryFallbackMaskingRuleScoreStore,
    ttl: int,
    clock: Clock,
) -> FallbackMaskingRuleScoreStore:
    return CachedFallbackMaskingRuleScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMaskingRuleScoreQuery:
    """Selects fallback masking rule scores. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMaskingRuleScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMaskingRuleScore]) -> list[FallbackMaskingRuleScore]:
        matched: list[FallbackMaskingRuleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_masking_rule_scores(
    store: FallbackMaskingRuleScoreStore,
    query: FallbackMaskingRuleScoreQuery,
) -> list[FallbackMaskingRuleScore]:
    return query.apply(store.list())


class FallbackMaskingRuleScoreAdjuster(Protocol):
    """One step of the fallback masking rule score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMaskingRuleScore, value: float) -> float: ...


@dataclass
class CapFallbackMaskingRuleScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackMaskingRuleScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackMaskingRuleScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMaskingRuleScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackMaskingRuleScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMaskingRuleScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryFallbackMaskingRuleScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: FallbackMaskingRuleScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackMaskingRuleScoreEngine:
    """Runs the fallback masking rule score steps in order and keeps a trace of each."""

    steps: list[FallbackMaskingRuleScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackMaskingRuleScore) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[FallbackMaskingRuleScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_masking_rule_score_engine(flags: Registry) -> FallbackMaskingRuleScoreEngine:
    return FallbackMaskingRuleScoreEngine(
        steps=[CapFallbackMaskingRuleScoreAdjuster(cap=22951.0), FlaggedFallbackMaskingRuleScoreAdjuster(flags=flags, flag="fallback-masking-rule-score-legacy", percent=9.2), PercentFallbackMaskingRuleScoreAdjuster(percent=-17.0), CategoryFallbackMaskingRuleScoreAdjuster(factors={"west": 1.38, "south": 0.72})],
        trace=[],
        floor=3.6,
        ceiling=52521.8,
    )


@dataclass
class FallbackMaskingRuleScoreView:
    """How screens and exports show a fallback masking rule score."""

    code_text: str
    name: str
    weight_text: str
    category_text: str
    summary: str
    status_label: str


def to_fallback_masking_rule_score_view(item: FallbackMaskingRuleScore) -> FallbackMaskingRuleScoreView:
    return FallbackMaskingRuleScoreView(
        code_text=item.code,
        name=item.name,
        weight_text=format(item.weight, ".2f"),
        category_text=item.category,
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_masking_rule_score_views(
    items: list[FallbackMaskingRuleScore],
) -> list[FallbackMaskingRuleScoreView]:
    views: list[FallbackMaskingRuleScoreView] = []
    for item in items:
        views.append(to_fallback_masking_rule_score_view(item))
    return views


def sum_fallback_masking_rule_score_view(view: FallbackMaskingRuleScoreView) -> float:
    parsed_weight = float(view.weight_text)
    return parsed_weight


def normalize_fallback_masking_rule_score_code(code: str) -> str:
    """Puts a fallback masking rule score code in its canonical FMRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FMRS-"):
        return clean
    return f"FMRS-{clean.replace(' ', '-')}"


def fallback_masking_rule_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_masking_rule_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_masking_rule_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6754.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6754.0:
            break
        spent += amount
        accepted += 1
    return accepted
