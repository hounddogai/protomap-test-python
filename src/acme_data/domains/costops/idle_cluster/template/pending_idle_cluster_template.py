"""Pending idle cluster templates: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingIdleClusterTemplateStatus(StrEnum):
    """Where a pending idle cluster template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingIdleClusterTemplate:
    """A pending idle cluster template. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    attributes: dict[str, str]
    notes: str
    status: PendingIdleClusterTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIdleClusterTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingIdleClusterTemplateStatus) -> bool:
        match self.status:
            case PendingIdleClusterTemplateStatus.CREATED:
                return next_ == PendingIdleClusterTemplateStatus.PUBLISHED
            case PendingIdleClusterTemplateStatus.VALIDATED:
                return next_ == PendingIdleClusterTemplateStatus.RETIRED
            case PendingIdleClusterTemplateStatus.PUBLISHED:
                return next_ == PendingIdleClusterTemplateStatus.RETIRED
        return False

    def move_to(self, next_: PendingIdleClusterTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending idle cluster template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending idle cluster template'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> PendingIdleClusterTemplate:
        return PendingIdleClusterTemplate(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            attributes=self.attributes,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_idle_cluster_template(code: str, label: str) -> PendingIdleClusterTemplate:
    """Starts a pending idle cluster template in status created."""
    return PendingIdleClusterTemplate(
        code=code,
        label=label,
        grace_days=0,
        attributes={},
        notes="",
        status=PendingIdleClusterTemplateStatus.CREATED,
    )


class PendingIdleClusterTemplateStore(Protocol):
    """Keeps pending idle cluster templates by code."""

    def find(self, code: str) -> PendingIdleClusterTemplate | None: ...

    def save(self, item: PendingIdleClusterTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingIdleClusterTemplate]: ...


@dataclass
class MemoryPendingIdleClusterTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingIdleClusterTemplate]
    order: list[str]

    def find(self, code: str) -> PendingIdleClusterTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingIdleClusterTemplate) -> None:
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

    def list(self) -> list[PendingIdleClusterTemplate]:
        out: list[PendingIdleClusterTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_idle_cluster_template_store() -> PendingIdleClusterTemplateStore:
    return MemoryPendingIdleClusterTemplateStore(items={}, order=[])


@dataclass
class CachedPendingIdleClusterTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingIdleClusterTemplateStore
    entries: dict[str, PendingIdleClusterTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingIdleClusterTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingIdleClusterTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingIdleClusterTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingIdleClusterTemplate]:
        return self.inner.list()


def new_cached_pending_idle_cluster_template_store(
    inner: MemoryPendingIdleClusterTemplateStore,
    ttl: int,
    clock: Clock,
) -> PendingIdleClusterTemplateStore:
    return CachedPendingIdleClusterTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingIdleClusterTemplateQuery:
    """Selects pending idle cluster templates. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingIdleClusterTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingIdleClusterTemplate]) -> list[PendingIdleClusterTemplate]:
        matched: list[PendingIdleClusterTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_idle_cluster_templates(
    store: PendingIdleClusterTemplateStore,
    query: PendingIdleClusterTemplateQuery,
) -> list[PendingIdleClusterTemplate]:
    return query.apply(store.list())


class PendingIdleClusterTemplateStep(Protocol):
    """One step of the pending idle cluster template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingIdleClusterTemplate, value: float) -> float: ...


@dataclass
class PercentPendingIdleClusterTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingIdleClusterTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingIdleClusterTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingIdleClusterTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingIdleClusterTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingIdleClusterTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingIdleClusterTemplateGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: PendingIdleClusterTemplate, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class FlaggedPendingIdleClusterTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingIdleClusterTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingIdleClusterTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingIdleClusterTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingIdleClusterTemplateEngine:
    """Runs the pending idle cluster template steps in order and keeps a trace of each."""

    steps: list[PendingIdleClusterTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingIdleClusterTemplate) -> float:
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

    def evaluate_all(self, items: list[PendingIdleClusterTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_idle_cluster_template_engine(flags: Registry) -> PendingIdleClusterTemplateEngine:
    return PendingIdleClusterTemplateEngine(
        steps=[PercentPendingIdleClusterTemplateAdjuster(percent=-16.9), TieredPendingIdleClusterTemplateAdjuster(bounds=[8495.0, 9428.0], rates=[0.94, 0.81]), CapPendingIdleClusterTemplateAdjuster(cap=32247.0), PendingIdleClusterTemplateGraceDaysOffsetAdjuster(weight=0.59), FlaggedPendingIdleClusterTemplateAdjuster(flags=flags, flag="pending-idle-cluster-template-seasonal", percent=-2.5), RoundingPendingIdleClusterTemplateAdjuster(step=0.25)],
        trace=[],
        floor=4.2,
        ceiling=13947.9,
    )


@dataclass
class PendingIdleClusterTemplateView:
    """How screens and exports show a pending idle cluster template."""

    code_text: str
    label: str
    grace_days: str
    notes: str
    status_label: str


def to_pending_idle_cluster_template_view(item: PendingIdleClusterTemplate) -> PendingIdleClusterTemplateView:
    return PendingIdleClusterTemplateView(
        code_text=item.code,
        label=item.label,
        grace_days=str(item.grace_days),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_pending_idle_cluster_template_views(
    items: list[PendingIdleClusterTemplate],
) -> list[PendingIdleClusterTemplateView]:
    views: list[PendingIdleClusterTemplateView] = []
    for item in items:
        views.append(to_pending_idle_cluster_template_view(item))
    return views


def sum_pending_idle_cluster_template_view(view: PendingIdleClusterTemplateView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class PendingIdleClusterTemplateReport:
    """Totals of pending idle cluster templates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_idle_cluster_template_report(
    title: str,
    items: list[PendingIdleClusterTemplate],
    clock: Clock,
) -> PendingIdleClusterTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingIdleClusterTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_idle_cluster_template(score: float) -> str:
    """Names the band a pending idle cluster template score falls in."""
    if score < 14.5:
        return "medium"
    if score < 31.2:
        return "ok"
    if score < 38.5:
        return "high"
    if score < 65.5:
        return "elevated"
    return "watch"


def pending_idle_cluster_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def pending_idle_cluster_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21131.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21131.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_pending_idle_cluster_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
