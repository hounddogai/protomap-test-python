"""Primary idle cluster templates: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryIdleClusterTemplateStatus(StrEnum):
    """Where a primary idle cluster template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryIdleClusterTemplate:
    """A primary idle cluster template. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    revision: int
    row_count: int
    category: str
    created_at: int
    feature_name: str
    status: PrimaryIdleClusterTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIdleClusterTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIdleClusterTemplateStatus) -> bool:
        match self.status:
            case PrimaryIdleClusterTemplateStatus.OPEN:
                match next_:
                    case PrimaryIdleClusterTemplateStatus.REOPENED:
                        return True
                return False
            case PrimaryIdleClusterTemplateStatus.IN_REVIEW:
                match next_:
                    case PrimaryIdleClusterTemplateStatus.RESOLVED | PrimaryIdleClusterTemplateStatus.ARCHIVED:
                        return True
                return False
            case PrimaryIdleClusterTemplateStatus.RESOLVED:
                return next_ == PrimaryIdleClusterTemplateStatus.REOPENED or next_ == PrimaryIdleClusterTemplateStatus.ARCHIVED
            case PrimaryIdleClusterTemplateStatus.REOPENED:
                return next_ == PrimaryIdleClusterTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryIdleClusterTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary idle cluster template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.created_at) - float(self.row_count), 2)

    def copy(self) -> PrimaryIdleClusterTemplate:
        return PrimaryIdleClusterTemplate(
            code=self.code,
            label=self.label,
            drift=self.drift,
            revision=self.revision,
            row_count=self.row_count,
            category=self.category,
            created_at=self.created_at,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_idle_cluster_template(code: str, label: str) -> PrimaryIdleClusterTemplate:
    """Starts a primary idle cluster template in status open."""
    return PrimaryIdleClusterTemplate(
        code=code,
        label=label,
        drift=0.0,
        revision=0,
        row_count=0,
        category="",
        created_at=0,
        feature_name="",
        status=PrimaryIdleClusterTemplateStatus.OPEN,
    )


class PrimaryIdleClusterTemplateStore(Protocol):
    """Keeps primary idle cluster templates by code."""

    def find(self, code: str) -> PrimaryIdleClusterTemplate | None: ...

    def save(self, item: PrimaryIdleClusterTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryIdleClusterTemplate]: ...


@dataclass
class MemoryPrimaryIdleClusterTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryIdleClusterTemplate]
    order: list[str]

    def find(self, code: str) -> PrimaryIdleClusterTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryIdleClusterTemplate) -> None:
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

    def list(self) -> list[PrimaryIdleClusterTemplate]:
        out: list[PrimaryIdleClusterTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_idle_cluster_template_store() -> PrimaryIdleClusterTemplateStore:
    return MemoryPrimaryIdleClusterTemplateStore(items={}, order=[])


@dataclass
class CachedPrimaryIdleClusterTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryIdleClusterTemplateStore
    entries: dict[str, PrimaryIdleClusterTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryIdleClusterTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryIdleClusterTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryIdleClusterTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryIdleClusterTemplate]:
        return self.inner.list()


def new_cached_primary_idle_cluster_template_store(
    inner: MemoryPrimaryIdleClusterTemplateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryIdleClusterTemplateStore:
    return CachedPrimaryIdleClusterTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryIdleClusterTemplateQuery:
    """Selects primary idle cluster templates. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryIdleClusterTemplate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryIdleClusterTemplate]) -> list[PrimaryIdleClusterTemplate]:
        matched: list[PrimaryIdleClusterTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_idle_cluster_templates(
    store: PrimaryIdleClusterTemplateStore,
    query: PrimaryIdleClusterTemplateQuery,
) -> list[PrimaryIdleClusterTemplate]:
    return query.apply(store.list())


class PrimaryIdleClusterTemplateFactor(Protocol):
    """One step of the primary idle cluster template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryIdleClusterTemplate, value: float) -> float: ...


@dataclass
class RoundingPrimaryIdleClusterTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryIdleClusterTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryIdleClusterTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryIdleClusterTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryIdleClusterTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryIdleClusterTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryIdleClusterTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryIdleClusterTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryIdleClusterTemplateRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: PrimaryIdleClusterTemplate, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CategoryPrimaryIdleClusterTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryIdleClusterTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryIdleClusterTemplateEngine:
    """Runs the primary idle cluster template steps in order and keeps a trace of each."""

    steps: list[PrimaryIdleClusterTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryIdleClusterTemplate) -> float:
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

    def evaluate_all(self, items: list[PrimaryIdleClusterTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_idle_cluster_template_engine(flags: Registry) -> PrimaryIdleClusterTemplateEngine:
    return PrimaryIdleClusterTemplateEngine(
        steps=[RoundingPrimaryIdleClusterTemplateAdjuster(step=0.5), CapPrimaryIdleClusterTemplateAdjuster(cap=49923.0), FlaggedPrimaryIdleClusterTemplateAdjuster(flags=flags, flag="primary-idle-cluster-template-legacy", percent=-8.7), MinimumPrimaryIdleClusterTemplateAdjuster(minimum=3.4), PrimaryIdleClusterTemplateRowCountOffsetAdjuster(weight=0.31), CategoryPrimaryIdleClusterTemplateAdjuster(factors={"central": 0.83})],
        trace=[],
        floor=2.0,
        ceiling=82913.8,
    )


@dataclass
class PrimaryIdleClusterTemplateView:
    """How screens and exports show a primary idle cluster template."""

    code: str
    label: str
    drift_text: str
    revision: str
    row_count: str
    category_text: str
    created_at_text: str
    feature_name: str
    status_label: str


def to_primary_idle_cluster_template_view(item: PrimaryIdleClusterTemplate) -> PrimaryIdleClusterTemplateView:
    return PrimaryIdleClusterTemplateView(
        code=item.code,
        label=item.label,
        drift_text=format(item.drift, ".2f"),
        revision=str(item.revision),
        row_count=str(item.row_count),
        category_text=item.category,
        created_at_text=str(item.created_at),
        feature_name=truncate(item.feature_name, 40),
        status_label=f"{item.status}".upper(),
    )


def to_primary_idle_cluster_template_views(
    items: list[PrimaryIdleClusterTemplate],
) -> list[PrimaryIdleClusterTemplateView]:
    views: list[PrimaryIdleClusterTemplateView] = []
    for item in items:
        views.append(to_primary_idle_cluster_template_view(item))
    return views


def sum_primary_idle_cluster_template_view(view: PrimaryIdleClusterTemplateView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_revision = int(view.revision)
    parsed_row_count = int(view.row_count)
    return parsed_drift + float(parsed_revision) + float(parsed_row_count)


def normalize_primary_idle_cluster_template_code(code: str) -> str:
    """Puts a primary idle cluster template code in its canonical PICT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PICT-"):
        return clean
    return f"PICT-{clean.replace(' ', '-')}"


def primary_idle_cluster_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def primary_idle_cluster_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def primary_idle_cluster_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
