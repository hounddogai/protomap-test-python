"""Dimension manifests: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DimensionManifestStatus(StrEnum):
    """Where a dimension manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionManifest:
    """A dimension manifest as the dimension team keeps it."""

    code: str
    title: str
    name: str
    watermark: int
    discount: float
    updated_at: int
    owner_id: str
    summary: str
    created_at: int
    external_ref: str
    status: DimensionManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionManifestStatus) -> bool:
        match self.status:
            case DimensionManifestStatus.PLANNED:
                return next_ == DimensionManifestStatus.SCHEDULED or next_ == DimensionManifestStatus.COMPLETED
            case DimensionManifestStatus.SCHEDULED:
                match next_:
                    case DimensionManifestStatus.IN_PROGRESS | DimensionManifestStatus.CANCELLED:
                        return True
                return False
            case DimensionManifestStatus.IN_PROGRESS:
                return next_ == DimensionManifestStatus.COMPLETED or next_ == DimensionManifestStatus.CANCELLED
            case DimensionManifestStatus.COMPLETED:
                return next_ == DimensionManifestStatus.CANCELLED
        return False

    def move_to(self, next_: DimensionManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'dimension manifest'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.discount * float(self.created_at), 2)

    def copy(self) -> DimensionManifest:
        return DimensionManifest(
            code=self.code,
            title=self.title,
            name=self.name,
            watermark=self.watermark,
            discount=self.discount,
            updated_at=self.updated_at,
            owner_id=self.owner_id,
            summary=self.summary,
            created_at=self.created_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dimension_manifest(code: str, title: str) -> DimensionManifest:
    """Starts a dimension manifest in status planned."""
    return DimensionManifest(
        code=code,
        title=title,
        name="",
        watermark=0,
        discount=0.0,
        updated_at=0,
        owner_id="",
        summary="",
        created_at=0,
        external_ref="",
        status=DimensionManifestStatus.PLANNED,
    )


class DimensionManifestRule(Protocol):
    """A rule a dimension manifest must pass. Check returns its problems, or none."""

    def check(self, item: DimensionManifest) -> list[str]: ...


@dataclass
class DimensionManifestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DimensionManifest) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionManifestTitleLengthRule:
    max_length: int

    def check(self, item: DimensionManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionManifestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DimensionManifest) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class DimensionManifestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DimensionManifest) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class DimensionManifestValidator:
    """Runs every rule of a dimension manifest."""

    rules: list[DimensionManifestRule]

    def validate(self, item: DimensionManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_manifest_validator() -> DimensionManifestValidator:
    return DimensionManifestValidator(
        rules=[DimensionManifestCreatedAtRangeRule(min=255, max=3600), DimensionManifestTitleLengthRule(max_length=86400), DimensionManifestDiscountRangeRule(min=6.8, max=4811.1), DimensionManifestWatermarkRangeRule(min=16, max=16)],
    )


class DimensionManifestStore(Protocol):
    """Keeps dimension manifests by code."""

    def find(self, code: str) -> DimensionManifest | None: ...

    def save(self, item: DimensionManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionManifest]: ...


@dataclass
class MemoryDimensionManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionManifest]
    order: list[str]

    def find(self, code: str) -> DimensionManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionManifest) -> None:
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

    def list(self) -> list[DimensionManifest]:
        out: list[DimensionManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_manifest_store() -> DimensionManifestStore:
    return MemoryDimensionManifestStore(items={}, order=[])


@dataclass
class CachedDimensionManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionManifestStore
    entries: dict[str, DimensionManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionManifest]:
        return self.inner.list()


def new_cached_dimension_manifest_store(
    inner: MemoryDimensionManifestStore,
    ttl: int,
    clock: Clock,
) -> DimensionManifestStore:
    return CachedDimensionManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionManifestQuery:
    """Selects dimension manifests. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionManifest]) -> list[DimensionManifest]:
        matched: list[DimensionManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_manifests(
    store: DimensionManifestStore,
    query: DimensionManifestQuery,
) -> list[DimensionManifest]:
    return query.apply(store.list())


@dataclass
class DimensionManifestView:
    """How screens and exports show a dimension manifest."""

    code: str
    title: str
    name: str
    watermark: str
    discount_text: str
    updated_at: str
    owner_id_text: str
    summary: str
    created_at: str
    external_ref: str
    status_label: str


def to_dimension_manifest_view(item: DimensionManifest) -> DimensionManifestView:
    return DimensionManifestView(
        code=item.code,
        title=item.title,
        name=item.name,
        watermark=str(item.watermark),
        discount_text=format(item.discount, ".2f"),
        updated_at=str(item.updated_at),
        owner_id_text=item.owner_id,
        summary=item.summary,
        created_at=str(item.created_at),
        external_ref=truncate(item.external_ref, 80),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_manifest_views(items: list[DimensionManifest]) -> list[DimensionManifestView]:
    views: list[DimensionManifestView] = []
    for item in items:
        views.append(to_dimension_manifest_view(item))
    return views


def sum_dimension_manifest_view(view: DimensionManifestView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_discount = float(view.discount_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_watermark) + parsed_discount + float(parsed_updated_at)


def dimension_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_dimension_manifest(score: float) -> str:
    """Names the band a dimension manifest score falls in."""
    if score < 47.9:
        return "watch"
    if score < 56.7:
        return "medium"
    if score < 57.4:
        return "minimal"
    if score < 86.5:
        return "critical"
    return "ok"
