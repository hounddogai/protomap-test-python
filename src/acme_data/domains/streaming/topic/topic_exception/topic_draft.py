"""Topic drafts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TopicDraftStatus(StrEnum):
    """Where a topic draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TopicDraft:
    """A topic draft as the topic team keeps it."""

    code: str
    label: str
    unit: str
    watermark: int
    notes: str
    approved: bool
    contact_email: str
    budget: float
    threshold: float
    external_ref: str
    reviewer: str
    status: TopicDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TopicDraftStatus) -> bool:
        match self.status:
            case TopicDraftStatus.PLANNED:
                return next_ == TopicDraftStatus.COMPLETED
            case TopicDraftStatus.SCHEDULED:
                return next_ == TopicDraftStatus.COMPLETED or next_ == TopicDraftStatus.CANCELLED
            case TopicDraftStatus.IN_PROGRESS:
                return next_ == TopicDraftStatus.CANCELLED
            case TopicDraftStatus.COMPLETED:
                return next_ == TopicDraftStatus.CANCELLED
        return False

    def move_to(self, next_: TopicDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.watermark) * self.threshold, 2)

    def copy(self) -> TopicDraft:
        return TopicDraft(
            code=self.code,
            label=self.label,
            unit=self.unit,
            watermark=self.watermark,
            notes=self.notes,
            approved=self.approved,
            contact_email=self.contact_email,
            budget=self.budget,
            threshold=self.threshold,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_topic_draft(code: str, label: str) -> TopicDraft:
    """Starts a topic draft in status planned."""
    return TopicDraft(
        code=code,
        label=label,
        unit="",
        watermark=0,
        notes="",
        approved=False,
        contact_email="",
        budget=0.0,
        threshold=0.0,
        external_ref="",
        reviewer="",
        status=TopicDraftStatus.PLANNED,
    )


class TopicDraftStore(Protocol):
    """Keeps topic drafts by code."""

    def find(self, code: str) -> TopicDraft | None: ...

    def save(self, item: TopicDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicDraft]: ...


@dataclass
class MemoryTopicDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicDraft]
    order: list[str]

    def find(self, code: str) -> TopicDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicDraft) -> None:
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

    def list(self) -> list[TopicDraft]:
        out: list[TopicDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_draft_store() -> TopicDraftStore:
    return MemoryTopicDraftStore(items={}, order=[])


@dataclass
class CachedTopicDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicDraftStore
    entries: dict[str, TopicDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicDraft]:
        return self.inner.list()


def new_cached_topic_draft_store(inner: MemoryTopicDraftStore, ttl: int, clock: Clock) -> TopicDraftStore:
    return CachedTopicDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicDraftQuery:
    """Selects topic drafts. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicDraft]) -> list[TopicDraft]:
        matched: list[TopicDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_drafts(store: TopicDraftStore, query: TopicDraftQuery) -> list[TopicDraft]:
    return query.apply(store.list())


class TopicDraftAdjuster(Protocol):
    """One step of the topic draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicDraft, value: float) -> float: ...


@dataclass
class RoundingTopicDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTopicDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicDraftBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: TopicDraft, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumTopicDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTopicDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicDraftEngine:
    """Runs the topic draft steps in order and keeps a trace of each."""

    steps: list[TopicDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicDraft) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[TopicDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_draft_engine() -> TopicDraftEngine:
    return TopicDraftEngine(
        steps=[RoundingTopicDraftAdjuster(step=1.0), TieredTopicDraftAdjuster(bounds=[2335.0, 8511.0], rates=[1.17, 1.04]), TopicDraftBudgetOffsetAdjuster(weight=0.71), MinimumTopicDraftAdjuster(minimum=19.1), CapTopicDraftAdjuster(cap=24160.0)],
        trace=[],
        floor=0.6,
        ceiling=60988.6,
    )


@dataclass
class TopicDraftView:
    """How screens and exports show a topic draft."""

    code_text: str
    label: str
    unit_text: str
    watermark: str
    notes: str
    approved_text: str
    contact_email: str
    budget: str
    threshold_text: str
    external_ref: str
    reviewer_text: str
    status_label: str


def to_topic_draft_view(item: TopicDraft) -> TopicDraftView:
    return TopicDraftView(
        code_text=truncate(item.code, 120),
        label=item.label,
        unit_text=truncate(item.unit, 120),
        watermark=str(item.watermark),
        notes=item.notes,
        approved_text=f"{item.approved}",
        contact_email=truncate(item.contact_email, 120),
        budget=format(item.budget, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        external_ref=item.external_ref,
        reviewer_text=truncate(item.reviewer, 64),
        status_label=f"{item.status}".upper(),
    )


def to_topic_draft_views(items: list[TopicDraft]) -> list[TopicDraftView]:
    views: list[TopicDraftView] = []
    for item in items:
        views.append(to_topic_draft_view(item))
    return views


def sum_topic_draft_view(view: TopicDraftView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_budget = float(view.budget)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_watermark) + parsed_budget + parsed_threshold


def merge_topic_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def topic_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7425.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7425.0:
            break
        spent += amount
        accepted += 1
    return accepted
