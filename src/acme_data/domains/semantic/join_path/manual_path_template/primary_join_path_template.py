"""Primary join path templates: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryJoinPathTemplateStatus(StrEnum):
    """Where a primary join path template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryJoinPathTemplate:
    """One primary join path template, with what the planners need to act on it."""

    code: str
    name: str
    created_at: int
    cost: float
    amount: float
    external_ref: str
    tags: list[str]
    unit: str
    label: str
    attempts: int
    status: PrimaryJoinPathTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryJoinPathTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryJoinPathTemplateStatus) -> bool:
        match self.status:
            case PrimaryJoinPathTemplateStatus.IDLE:
                match next_:
                    case PrimaryJoinPathTemplateStatus.READY:
                        return True
                return False
            case PrimaryJoinPathTemplateStatus.WARMING:
                match next_:
                    case PrimaryJoinPathTemplateStatus.DRAINING | PrimaryJoinPathTemplateStatus.STOPPED:
                        return True
                return False
            case PrimaryJoinPathTemplateStatus.READY:
                return next_ == PrimaryJoinPathTemplateStatus.DRAINING
            case PrimaryJoinPathTemplateStatus.DRAINING:
                return next_ == PrimaryJoinPathTemplateStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryJoinPathTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary join path template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.amount * float(self.created_at), 2)

    def copy(self) -> PrimaryJoinPathTemplate:
        return PrimaryJoinPathTemplate(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            cost=self.cost,
            amount=self.amount,
            external_ref=self.external_ref,
            tags=self.tags,
            unit=self.unit,
            label=self.label,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_join_path_template(code: str, name: str) -> PrimaryJoinPathTemplate:
    """Starts a primary join path template in status idle."""
    return PrimaryJoinPathTemplate(
        code=code,
        name=name,
        created_at=0,
        cost=0.0,
        amount=0.0,
        external_ref="",
        tags=[],
        unit="",
        label="",
        attempts=0,
        status=PrimaryJoinPathTemplateStatus.IDLE,
    )


class PrimaryJoinPathTemplateStore(Protocol):
    """Keeps primary join path templates by code."""

    def find(self, code: str) -> PrimaryJoinPathTemplate | None: ...

    def save(self, item: PrimaryJoinPathTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryJoinPathTemplate]: ...


@dataclass
class MemoryPrimaryJoinPathTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryJoinPathTemplate]
    order: list[str]

    def find(self, code: str) -> PrimaryJoinPathTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryJoinPathTemplate) -> None:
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

    def list(self) -> list[PrimaryJoinPathTemplate]:
        out: list[PrimaryJoinPathTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_join_path_template_store() -> PrimaryJoinPathTemplateStore:
    return MemoryPrimaryJoinPathTemplateStore(items={}, order=[])


@dataclass
class CachedPrimaryJoinPathTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryJoinPathTemplateStore
    entries: dict[str, PrimaryJoinPathTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryJoinPathTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryJoinPathTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryJoinPathTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryJoinPathTemplate]:
        return self.inner.list()


def new_cached_primary_join_path_template_store(
    inner: MemoryPrimaryJoinPathTemplateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryJoinPathTemplateStore:
    return CachedPrimaryJoinPathTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryJoinPathTemplateQuery:
    """Selects primary join path templates. Empty fields match all."""

    unit: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryJoinPathTemplate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryJoinPathTemplate]) -> list[PrimaryJoinPathTemplate]:
        matched: list[PrimaryJoinPathTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_join_path_templates(
    store: PrimaryJoinPathTemplateStore,
    query: PrimaryJoinPathTemplateQuery,
) -> list[PrimaryJoinPathTemplate]:
    return query.apply(store.list())


class PrimaryJoinPathTemplateAdjuster(Protocol):
    """One step of the primary join path template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryJoinPathTemplate, value: float) -> float: ...


@dataclass
class CapPrimaryJoinPathTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryJoinPathTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryJoinPathTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryJoinPathTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryJoinPathTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryJoinPathTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryJoinPathTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryJoinPathTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryJoinPathTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryJoinPathTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryJoinPathTemplateCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PrimaryJoinPathTemplate, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PrimaryJoinPathTemplateEngine:
    """Runs the primary join path template steps in order and keeps a trace of each."""

    steps: list[PrimaryJoinPathTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryJoinPathTemplate) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[PrimaryJoinPathTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_join_path_template_engine(flags: Registry) -> PrimaryJoinPathTemplateEngine:
    return PrimaryJoinPathTemplateEngine(
        steps=[CapPrimaryJoinPathTemplateAdjuster(cap=18057.0), FlaggedPrimaryJoinPathTemplateAdjuster(flags=flags, flag="primary-join-path-template-fallback", percent=4.5), PercentPrimaryJoinPathTemplateAdjuster(percent=14.0), TieredPrimaryJoinPathTemplateAdjuster(bounds=[6983.0, 8225.0], rates=[0.85, 1.07]), RoundingPrimaryJoinPathTemplateAdjuster(step=0.05), PrimaryJoinPathTemplateCostOffsetAdjuster(weight=0.23)],
        trace=[],
        floor=2.8,
        ceiling=42757.4,
    )


@dataclass
class PrimaryJoinPathTemplateView:
    """How screens and exports show a primary join path template."""

    code: str
    name_text: str
    created_at: str
    cost: str
    amount: str
    external_ref: str
    unit: str
    label: str
    attempts: str
    status_label: str


def to_primary_join_path_template_view(item: PrimaryJoinPathTemplate) -> PrimaryJoinPathTemplateView:
    return PrimaryJoinPathTemplateView(
        code=truncate(item.code, 120),
        name_text=truncate(item.name, 40),
        created_at=str(item.created_at),
        cost=format(item.cost, ".2f"),
        amount=format(item.amount, ".2f"),
        external_ref=item.external_ref,
        unit=truncate(item.unit, 120),
        label=item.label,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_primary_join_path_template_views(items: list[PrimaryJoinPathTemplate]) -> list[PrimaryJoinPathTemplateView]:
    views: list[PrimaryJoinPathTemplateView] = []
    for item in items:
        views.append(to_primary_join_path_template_view(item))
    return views


def sum_primary_join_path_template_view(view: PrimaryJoinPathTemplateView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount)
    return float(parsed_created_at) + parsed_cost + parsed_amount


@dataclass
class PrimaryJoinPathTemplateReport:
    """Totals of primary join path templates by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_primary_join_path_template_report(
    title: str,
    items: list[PrimaryJoinPathTemplate],
    clock: Clock,
) -> PrimaryJoinPathTemplateReport:
    groups: dict[str, list[PrimaryJoinPathTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryJoinPathTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PrimaryJoinPathTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_join_path_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_join_path_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_primary_join_path_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
