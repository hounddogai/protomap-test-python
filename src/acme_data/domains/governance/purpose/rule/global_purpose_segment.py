"""Global purpose segments: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_proposal.masking_rule_exception import (
    MaskingRuleException,
    classify_masking_rule_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class GlobalPurposeSegmentStatus(StrEnum):
    """Where a global purpose segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalPurposeSegment:
    """One global purpose segment, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    ceiling: float
    amount: float
    status: GlobalPurposeSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPurposeSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalPurposeSegmentStatus) -> bool:
        match self.status:
            case GlobalPurposeSegmentStatus.PLANNED:
                match next_:
                    case GlobalPurposeSegmentStatus.SCHEDULED | GlobalPurposeSegmentStatus.CANCELLED:
                        return True
                return False
            case GlobalPurposeSegmentStatus.SCHEDULED:
                return next_ == GlobalPurposeSegmentStatus.CANCELLED
            case GlobalPurposeSegmentStatus.IN_PROGRESS:
                match next_:
                    case GlobalPurposeSegmentStatus.COMPLETED | GlobalPurposeSegmentStatus.CANCELLED:
                        return True
                return False
            case GlobalPurposeSegmentStatus.COMPLETED:
                return next_ == GlobalPurposeSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalPurposeSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global purpose segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(self.ceiling * self.amount, 2)

    def copy(self) -> GlobalPurposeSegment:
        return GlobalPurposeSegment(
            code=self.code,
            name=self.name,
            description=self.description,
            ceiling=self.ceiling,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_purpose_segment(code: str, name: str) -> GlobalPurposeSegment:
    """Starts a global purpose segment in status planned."""
    return GlobalPurposeSegment(
        code=code,
        name=name,
        description="",
        ceiling=0.0,
        amount=0.0,
        status=GlobalPurposeSegmentStatus.PLANNED,
    )


class GlobalPurposeSegmentStore(Protocol):
    """Keeps global purpose segments by code."""

    def find(self, code: str) -> GlobalPurposeSegment | None: ...

    def save(self, item: GlobalPurposeSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalPurposeSegment]: ...


@dataclass
class MemoryGlobalPurposeSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalPurposeSegment]
    order: list[str]

    def find(self, code: str) -> GlobalPurposeSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalPurposeSegment) -> None:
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

    def list(self) -> list[GlobalPurposeSegment]:
        out: list[GlobalPurposeSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_purpose_segment_store() -> GlobalPurposeSegmentStore:
    return MemoryGlobalPurposeSegmentStore(items={}, order=[])


@dataclass
class CachedGlobalPurposeSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalPurposeSegmentStore
    entries: dict[str, GlobalPurposeSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalPurposeSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalPurposeSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalPurposeSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalPurposeSegment]:
        return self.inner.list()


def new_cached_global_purpose_segment_store(
    inner: MemoryGlobalPurposeSegmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalPurposeSegmentStore:
    return CachedGlobalPurposeSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalPurposeSegmentQuery:
    """Selects global purpose segments. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalPurposeSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalPurposeSegment]) -> list[GlobalPurposeSegment]:
        matched: list[GlobalPurposeSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_purpose_segments(
    store: GlobalPurposeSegmentStore,
    query: GlobalPurposeSegmentQuery,
) -> list[GlobalPurposeSegment]:
    return query.apply(store.list())


class GlobalPurposeSegmentModifier(Protocol):
    """One step of the global purpose segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalPurposeSegment, value: float) -> float: ...


@dataclass
class NameGlobalPurposeSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalPurposeSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalPurposeSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalPurposeSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalPurposeSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalPurposeSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalPurposeSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalPurposeSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalPurposeSegmentEngine:
    """Runs the global purpose segment steps in order and keeps a trace of each."""

    steps: list[GlobalPurposeSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalPurposeSegment) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[GlobalPurposeSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_purpose_segment_engine() -> GlobalPurposeSegmentEngine:
    return GlobalPurposeSegmentEngine(
        steps=[NameGlobalPurposeSegmentAdjuster(factors={"west": 0.7, "east": 1.19, "central": 1.18}), PercentGlobalPurposeSegmentAdjuster(percent=0.0), CapGlobalPurposeSegmentAdjuster(cap=16164.0), MinimumGlobalPurposeSegmentAdjuster(minimum=32.0)],
        trace=[],
        floor=2.6,
        ceiling=34157.5,
    )


@dataclass
class GlobalPurposeSegmentView:
    """How screens and exports show a global purpose segment."""

    code: str
    name_text: str
    description_text: str
    ceiling: str
    amount_text: str
    status_label: str


def to_global_purpose_segment_view(item: GlobalPurposeSegment) -> GlobalPurposeSegmentView:
    return GlobalPurposeSegmentView(
        code=item.code,
        name_text=item.name,
        description_text=item.description,
        ceiling=format(item.ceiling, ".2f"),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_purpose_segment_views(items: list[GlobalPurposeSegment]) -> list[GlobalPurposeSegmentView]:
    views: list[GlobalPurposeSegmentView] = []
    for item in items:
        views.append(to_global_purpose_segment_view(item))
    return views


def sum_global_purpose_segment_view(view: GlobalPurposeSegmentView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_amount = float(view.amount_text)
    return parsed_ceiling + parsed_amount


def classify_global_purpose_segment(score: float) -> str:
    """Names the band a global purpose segment score falls in."""
    if score < 20.7:
        return "medium"
    if score < 68.8:
        return "critical"
    if score < 72.9:
        return "high"
    if score < 78.8:
        return "ok"
    return "minimal"


def normalize_global_purpose_segment_code(code: str) -> str:
    """Puts a global purpose segment code in its canonical GPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GPS-"):
        return clean
    return f"GPS-{clean.replace(' ', '-')}"


def merge_global_purpose_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_purpose_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68426.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68426.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_masking_rule_exceptions_for_segment(items: list[MaskingRuleException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_global_purpose_segments_from_exception(items: list[MaskingRuleException]) -> list[GlobalPurposeSegment]:
    out: list[GlobalPurposeSegment] = []
    for item in items:
        derived = new_global_purpose_segment(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_global_purpose_segment(item: GlobalPurposeSegment) -> str:
    return classify_masking_rule_exception(item.projected_value())
