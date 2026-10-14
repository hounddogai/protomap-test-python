"""Pending mapping reviews: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingMappingReviewStatus(StrEnum):
    """Where a pending mapping review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingMappingReview:
    """The record of a pending mapping review and its current status."""

    code: str
    label: str
    active: bool
    drift: float
    expires_at: int
    ratio: float
    created_at: int
    status: PendingMappingReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMappingReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingMappingReviewStatus) -> bool:
        match self.status:
            case PendingMappingReviewStatus.OPEN:
                return next_ == PendingMappingReviewStatus.ARCHIVED
            case PendingMappingReviewStatus.IN_REVIEW:
                return next_ == PendingMappingReviewStatus.RESOLVED or next_ == PendingMappingReviewStatus.REOPENED
            case PendingMappingReviewStatus.RESOLVED:
                return next_ == PendingMappingReviewStatus.REOPENED or next_ == PendingMappingReviewStatus.ARCHIVED
            case PendingMappingReviewStatus.REOPENED:
                match next_:
                    case PendingMappingReviewStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingMappingReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending mapping review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.expires_at) + self.ratio, 2)

    def copy(self) -> PendingMappingReview:
        return PendingMappingReview(
            code=self.code,
            label=self.label,
            active=self.active,
            drift=self.drift,
            expires_at=self.expires_at,
            ratio=self.ratio,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_mapping_review(code: str, label: str) -> PendingMappingReview:
    """Starts a pending mapping review in status open."""
    return PendingMappingReview(
        code=code,
        label=label,
        active=False,
        drift=0.0,
        expires_at=0,
        ratio=0.0,
        created_at=0,
        status=PendingMappingReviewStatus.OPEN,
    )


class PendingMappingReviewRule(Protocol):
    """A rule a pending mapping review must pass. Check returns its problems, or none."""

    def check(self, item: PendingMappingReview) -> list[str]: ...


@dataclass
class PendingMappingReviewExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingMappingReview) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingMappingReviewRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingMappingReview) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingMappingReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PendingMappingReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class PendingMappingReviewCodePrefixRule:
    prefix: str

    def check(self, item: PendingMappingReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingMappingReviewLabelLengthRule:
    max_length: int

    def check(self, item: PendingMappingReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMappingReviewValidator:
    """Runs every rule of a pending mapping review."""

    rules: list[PendingMappingReviewRule]

    def validate(self, item: PendingMappingReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingMappingReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMappingReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_mapping_review_validator() -> PendingMappingReviewValidator:
    return PendingMappingReviewValidator(
        rules=[PendingMappingReviewExpiresAtRangeRule(min=120, max=255), PendingMappingReviewRatioRangeRule(min=3.3, max=1940.4), PendingMappingReviewAllowedLabelRule(allowed=["legacy", "adaptive", "pending"]), PendingMappingReviewCodePrefixRule(prefix="OPS"), PendingMappingReviewLabelLengthRule(max_length=86400)],
    )


class PendingMappingReviewStore(Protocol):
    """Keeps pending mapping reviews by code."""

    def find(self, code: str) -> PendingMappingReview | None: ...

    def save(self, item: PendingMappingReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMappingReview]: ...


@dataclass
class MemoryPendingMappingReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMappingReview]
    order: list[str]

    def find(self, code: str) -> PendingMappingReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMappingReview) -> None:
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

    def list(self) -> list[PendingMappingReview]:
        out: list[PendingMappingReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_mapping_review_store() -> PendingMappingReviewStore:
    return MemoryPendingMappingReviewStore(items={}, order=[])


@dataclass
class CachedPendingMappingReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMappingReviewStore
    entries: dict[str, PendingMappingReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMappingReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMappingReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMappingReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMappingReview]:
        return self.inner.list()


def new_cached_pending_mapping_review_store(
    inner: MemoryPendingMappingReviewStore,
    ttl: int,
    clock: Clock,
) -> PendingMappingReviewStore:
    return CachedPendingMappingReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMappingReviewQuery:
    """Selects pending mapping reviews. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMappingReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMappingReview]) -> list[PendingMappingReview]:
        matched: list[PendingMappingReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_mapping_reviews(
    store: PendingMappingReviewStore,
    query: PendingMappingReviewQuery,
) -> list[PendingMappingReview]:
    return query.apply(store.list())


class PendingMappingReviewFactor(Protocol):
    """One step of the pending mapping review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingMappingReview, value: float) -> float: ...


@dataclass
class CapPendingMappingReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingMappingReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelPendingMappingReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingMappingReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingMappingReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingMappingReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPendingMappingReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingMappingReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingMappingReviewEngine:
    """Runs the pending mapping review steps in order and keeps a trace of each."""

    steps: list[PendingMappingReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingMappingReview) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingMappingReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_mapping_review_engine() -> PendingMappingReviewEngine:
    return PendingMappingReviewEngine(
        steps=[CapPendingMappingReviewAdjuster(cap=22919.0), LabelPendingMappingReviewAdjuster(factors={"east": 1.34}), MinimumPendingMappingReviewAdjuster(minimum=27.3), RoundingPendingMappingReviewAdjuster(step=0.05)],
        trace=[],
        floor=4.4,
        ceiling=3526.9,
    )


@dataclass
class PendingMappingReviewView:
    """How screens and exports show a pending mapping review."""

    code: str
    label_text: str
    active: str
    drift_text: str
    expires_at_text: str
    ratio: str
    created_at_text: str
    status_label: str


def to_pending_mapping_review_view(item: PendingMappingReview) -> PendingMappingReviewView:
    return PendingMappingReviewView(
        code=truncate(item.code, 64),
        label_text=truncate(item.label, 120),
        active=f"{item.active}",
        drift_text=format(item.drift, ".2f"),
        expires_at_text=str(item.expires_at),
        ratio=format(item.ratio, ".2f"),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_mapping_review_views(items: list[PendingMappingReview]) -> list[PendingMappingReviewView]:
    views: list[PendingMappingReviewView] = []
    for item in items:
        views.append(to_pending_mapping_review_view(item))
    return views


def sum_pending_mapping_review_view(view: PendingMappingReviewView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_expires_at = int(view.expires_at_text)
    parsed_ratio = float(view.ratio)
    return parsed_drift + float(parsed_expires_at) + parsed_ratio


def merge_pending_mapping_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_mapping_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def pending_mapping_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43836.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43836.0:
            break
        spent += amount
        accepted += 1
    return accepted
