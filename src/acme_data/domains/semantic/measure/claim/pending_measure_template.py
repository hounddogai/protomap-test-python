"""Pending measure templates: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.digest.weighted_view_review import (
    WeightedViewReview,
    classify_weighted_view_review,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingMeasureTemplateStatus(StrEnum):
    """Where a pending measure template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingMeasureTemplate:
    """The record of a pending measure template and its current status."""

    code: str
    label: str
    priority: int
    revision: int
    cost: float
    retries: int
    tags: list[str]
    status: PendingMeasureTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMeasureTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingMeasureTemplateStatus) -> bool:
        match self.status:
            case PendingMeasureTemplateStatus.DRAFT:
                return next_ == PendingMeasureTemplateStatus.ACTIVE or next_ == PendingMeasureTemplateStatus.SUSPENDED
            case PendingMeasureTemplateStatus.PENDING:
                return next_ == PendingMeasureTemplateStatus.ACTIVE
            case PendingMeasureTemplateStatus.ACTIVE:
                match next_:
                    case PendingMeasureTemplateStatus.SUSPENDED | PendingMeasureTemplateStatus.CLOSED:
                        return True
                return False
            case PendingMeasureTemplateStatus.SUSPENDED:
                match next_:
                    case PendingMeasureTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingMeasureTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending measure template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'pending measure template'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.retries) - float(self.priority), 2)

    def copy(self) -> PendingMeasureTemplate:
        return PendingMeasureTemplate(
            code=self.code,
            label=self.label,
            priority=self.priority,
            revision=self.revision,
            cost=self.cost,
            retries=self.retries,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_measure_template(code: str, label: str) -> PendingMeasureTemplate:
    """Starts a pending measure template in status draft."""
    return PendingMeasureTemplate(
        code=code,
        label=label,
        priority=0,
        revision=0,
        cost=0.0,
        retries=0,
        tags=[],
        status=PendingMeasureTemplateStatus.DRAFT,
    )


class PendingMeasureTemplateStore(Protocol):
    """Keeps pending measure templates by code."""

    def find(self, code: str) -> PendingMeasureTemplate | None: ...

    def save(self, item: PendingMeasureTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMeasureTemplate]: ...


@dataclass
class MemoryPendingMeasureTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMeasureTemplate]
    order: list[str]

    def find(self, code: str) -> PendingMeasureTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMeasureTemplate) -> None:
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

    def list(self) -> list[PendingMeasureTemplate]:
        out: list[PendingMeasureTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_measure_template_store() -> PendingMeasureTemplateStore:
    return MemoryPendingMeasureTemplateStore(items={}, order=[])


@dataclass
class CachedPendingMeasureTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMeasureTemplateStore
    entries: dict[str, PendingMeasureTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMeasureTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMeasureTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMeasureTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMeasureTemplate]:
        return self.inner.list()


def new_cached_pending_measure_template_store(
    inner: MemoryPendingMeasureTemplateStore,
    ttl: int,
    clock: Clock,
) -> PendingMeasureTemplateStore:
    return CachedPendingMeasureTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMeasureTemplateQuery:
    """Selects pending measure templates. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMeasureTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMeasureTemplate]) -> list[PendingMeasureTemplate]:
        matched: list[PendingMeasureTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_measure_templates(
    store: PendingMeasureTemplateStore,
    query: PendingMeasureTemplateQuery,
) -> list[PendingMeasureTemplate]:
    return query.apply(store.list())


@dataclass
class PendingMeasureTemplateView:
    """How screens and exports show a pending measure template."""

    code: str
    label: str
    priority: str
    revision_text: str
    cost: str
    retries: str
    status_label: str


def to_pending_measure_template_view(item: PendingMeasureTemplate) -> PendingMeasureTemplateView:
    return PendingMeasureTemplateView(
        code=item.code,
        label=item.label,
        priority=str(item.priority),
        revision_text=str(item.revision),
        cost=format(item.cost, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_pending_measure_template_views(items: list[PendingMeasureTemplate]) -> list[PendingMeasureTemplateView]:
    views: list[PendingMeasureTemplateView] = []
    for item in items:
        views.append(to_pending_measure_template_view(item))
    return views


def sum_pending_measure_template_view(view: PendingMeasureTemplateView) -> float:
    parsed_priority = int(view.priority)
    parsed_revision = int(view.revision_text)
    parsed_cost = float(view.cost)
    return float(parsed_priority) + float(parsed_revision) + parsed_cost


def classify_pending_measure_template(score: float) -> str:
    """Names the band a pending measure template score falls in."""
    if score < 10.7:
        return "medium"
    if score < 45.1:
        return "minimal"
    if score < 60.7:
        return "high"
    if score < 92.2:
        return "elevated"
    return "low"


def probe_pending_measure_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-measure-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_measure_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_measure_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6643.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6643.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_view_reviews_for_template(items: list[WeightedViewReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_pending_measure_templates_from_review(items: list[WeightedViewReview]) -> list[PendingMeasureTemplate]:
    out: list[PendingMeasureTemplate] = []
    for item in items:
        derived = new_pending_measure_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_pending_measure_template(item: PendingMeasureTemplate) -> str:
    return classify_weighted_view_review(item.net_value())
