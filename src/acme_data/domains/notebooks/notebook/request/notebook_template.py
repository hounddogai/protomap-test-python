"""Notebook templates: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookTemplateStatus(StrEnum):
    """Where a notebook template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class NotebookTemplate:
    """A notebook template as the notebook team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    row_count: int
    label: str
    created_at: int
    sequence: int
    null_ratio: float
    starts_at: int
    status: NotebookTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: NotebookTemplateStatus) -> bool:
        match self.status:
            case NotebookTemplateStatus.IDLE:
                return next_ == NotebookTemplateStatus.DRAINING
            case NotebookTemplateStatus.WARMING:
                return next_ == NotebookTemplateStatus.DRAINING or next_ == NotebookTemplateStatus.STOPPED
            case NotebookTemplateStatus.READY:
                match next_:
                    case NotebookTemplateStatus.DRAINING | NotebookTemplateStatus.STOPPED:
                        return True
                return False
            case NotebookTemplateStatus.DRAINING:
                match next_:
                    case NotebookTemplateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'notebook template'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.starts_at) - self.null_ratio, 2)

    def copy(self) -> NotebookTemplate:
        return NotebookTemplate(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            row_count=self.row_count,
            label=self.label,
            created_at=self.created_at,
            sequence=self.sequence,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_template(code: str, name: str) -> NotebookTemplate:
    """Starts a notebook template in status idle."""
    return NotebookTemplate(
        code=code,
        name=name,
        attributes={},
        row_count=0,
        label="",
        created_at=0,
        sequence=0,
        null_ratio=0.0,
        starts_at=0,
        status=NotebookTemplateStatus.IDLE,
    )


class NotebookTemplateStore(Protocol):
    """Keeps notebook templates by code."""

    def find(self, code: str) -> NotebookTemplate | None: ...

    def save(self, item: NotebookTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookTemplate]: ...


@dataclass
class MemoryNotebookTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookTemplate]
    order: list[str]

    def find(self, code: str) -> NotebookTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookTemplate) -> None:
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

    def list(self) -> list[NotebookTemplate]:
        out: list[NotebookTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_template_store() -> NotebookTemplateStore:
    return MemoryNotebookTemplateStore(items={}, order=[])


@dataclass
class CachedNotebookTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookTemplateStore
    entries: dict[str, NotebookTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookTemplate]:
        return self.inner.list()


def new_cached_notebook_template_store(
    inner: MemoryNotebookTemplateStore,
    ttl: int,
    clock: Clock,
) -> NotebookTemplateStore:
    return CachedNotebookTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookTemplateQuery:
    """Selects notebook templates. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookTemplate]) -> list[NotebookTemplate]:
        matched: list[NotebookTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_templates(store: NotebookTemplateStore, query: NotebookTemplateQuery) -> list[NotebookTemplate]:
    return query.apply(store.list())


class NotebookTemplateAdjuster(Protocol):
    """One step of the notebook template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookTemplate, value: float) -> float: ...


@dataclass
class PercentNotebookTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingNotebookTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapNotebookTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameNotebookTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: NotebookTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredNotebookTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookTemplateEngine:
    """Runs the notebook template steps in order and keeps a trace of each."""

    steps: list[NotebookTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: NotebookTemplate) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_notebook_template_engine() -> NotebookTemplateEngine:
    return NotebookTemplateEngine(
        steps=[PercentNotebookTemplateAdjuster(percent=5.5), RoundingNotebookTemplateAdjuster(step=0.1), CapNotebookTemplateAdjuster(cap=35054.0), NameNotebookTemplateAdjuster(factors={"south": 1.05, "west": 0.9}), TieredNotebookTemplateAdjuster(bounds=[399.0, 9451.0], rates=[1.04, 1.0])],
        trace=[],
        floor=4.3,
        ceiling=42905.1,
    )


@dataclass
class NotebookTemplateView:
    """How screens and exports show a notebook template."""

    code_text: str
    name_text: str
    row_count_text: str
    label: str
    created_at_text: str
    sequence: str
    null_ratio_text: str
    starts_at: str
    status_label: str


def to_notebook_template_view(item: NotebookTemplate) -> NotebookTemplateView:
    return NotebookTemplateView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        row_count_text=str(item.row_count),
        label=item.label,
        created_at_text=str(item.created_at),
        sequence=str(item.sequence),
        null_ratio_text=format(item.null_ratio, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_template_views(items: list[NotebookTemplate]) -> list[NotebookTemplateView]:
    views: list[NotebookTemplateView] = []
    for item in items:
        views.append(to_notebook_template_view(item))
    return views


def sum_notebook_template_view(view: NotebookTemplateView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_created_at = int(view.created_at_text)
    parsed_sequence = int(view.sequence)
    return float(parsed_row_count) + float(parsed_created_at) + float(parsed_sequence)


@dataclass
class NotebookTemplateReport:
    """Totals of notebook templates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_notebook_template_report(
    title: str,
    items: list[NotebookTemplate],
    clock: Clock,
) -> NotebookTemplateReport:
    groups: dict[str, list[NotebookTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return NotebookTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_notebook_template_code(code: str) -> str:
    """Puts a notebook template code in its canonical NT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NT-"):
        return clean
    return f"NT-{clean.replace(' ', '-')}"


def notebook_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def notebook_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_notebook_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
