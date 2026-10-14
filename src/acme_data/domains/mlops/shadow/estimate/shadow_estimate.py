"""Shadow estimates: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ShadowEstimateStatus(StrEnum):
    """Where a shadow estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowEstimate:
    """A shadow estimate as the shadow team keeps it."""

    code: str
    title: str
    limit: int
    attributes: dict[str, str]
    unit: str
    summary: str
    row_count: int
    description: str
    cost: float
    revision: int
    status: ShadowEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowEstimateStatus) -> bool:
        match self.status:
            case ShadowEstimateStatus.DRAFT:
                return next_ == ShadowEstimateStatus.PENDING or next_ == ShadowEstimateStatus.ACTIVE
            case ShadowEstimateStatus.PENDING:
                match next_:
                    case ShadowEstimateStatus.SUSPENDED:
                        return True
                return False
            case ShadowEstimateStatus.ACTIVE:
                match next_:
                    case ShadowEstimateStatus.SUSPENDED:
                        return True
                return False
            case ShadowEstimateStatus.SUSPENDED:
                return next_ == ShadowEstimateStatus.CLOSED
        return False

    def move_to(self, next_: ShadowEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.limit) * self.cost, 2)

    def copy(self) -> ShadowEstimate:
        return ShadowEstimate(
            code=self.code,
            title=self.title,
            limit=self.limit,
            attributes=self.attributes,
            unit=self.unit,
            summary=self.summary,
            row_count=self.row_count,
            description=self.description,
            cost=self.cost,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_shadow_estimate(code: str, title: str) -> ShadowEstimate:
    """Starts a shadow estimate in status draft."""
    return ShadowEstimate(
        code=code,
        title=title,
        limit=0,
        attributes={},
        unit="",
        summary="",
        row_count=0,
        description="",
        cost=0.0,
        revision=0,
        status=ShadowEstimateStatus.DRAFT,
    )


class ShadowEstimateStore(Protocol):
    """Keeps shadow estimates by code."""

    def find(self, code: str) -> ShadowEstimate | None: ...

    def save(self, item: ShadowEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowEstimate]: ...


@dataclass
class MemoryShadowEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowEstimate]
    order: list[str]

    def find(self, code: str) -> ShadowEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowEstimate) -> None:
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

    def list(self) -> list[ShadowEstimate]:
        out: list[ShadowEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_estimate_store() -> ShadowEstimateStore:
    return MemoryShadowEstimateStore(items={}, order=[])


@dataclass
class CachedShadowEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowEstimateStore
    entries: dict[str, ShadowEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowEstimate]:
        return self.inner.list()


def new_cached_shadow_estimate_store(
    inner: MemoryShadowEstimateStore,
    ttl: int,
    clock: Clock,
) -> ShadowEstimateStore:
    return CachedShadowEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowEstimateQuery:
    """Selects shadow estimates. Empty fields match all."""

    unit: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowEstimate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowEstimate]) -> list[ShadowEstimate]:
        matched: list[ShadowEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_estimates(store: ShadowEstimateStore, query: ShadowEstimateQuery) -> list[ShadowEstimate]:
    return query.apply(store.list())


@dataclass
class ShadowEstimateView:
    """How screens and exports show a shadow estimate."""

    code: str
    title: str
    limit: str
    unit: str
    summary: str
    row_count: str
    description: str
    cost: str
    revision_text: str
    status_label: str


def to_shadow_estimate_view(item: ShadowEstimate) -> ShadowEstimateView:
    return ShadowEstimateView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 120),
        limit=str(item.limit),
        unit=item.unit,
        summary=item.summary,
        row_count=str(item.row_count),
        description=item.description,
        cost=format(item.cost, ".2f"),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_estimate_views(items: list[ShadowEstimate]) -> list[ShadowEstimateView]:
    views: list[ShadowEstimateView] = []
    for item in items:
        views.append(to_shadow_estimate_view(item))
    return views


def sum_shadow_estimate_view(view: ShadowEstimateView) -> float:
    parsed_limit = int(view.limit)
    parsed_row_count = int(view.row_count)
    parsed_cost = float(view.cost)
    return float(parsed_limit) + float(parsed_row_count) + parsed_cost


def shadow_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def shadow_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44138.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44138.0:
            break
        spent += amount
        accepted += 1
    return accepted


def shadow_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_shadow_estimate_code(code: str) -> str:
    """Puts a shadow estimate code in its canonical SE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SE-"):
        return clean
    return f"SE-{clean.replace(' ', '-')}"
