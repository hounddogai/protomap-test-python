"""Parameter assignments: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.group.notebook_audit import NotebookAudit
from acme_data.domains.notebooks.notebook.group.notebook_group import notebook_group_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterAssignmentStatus(StrEnum):
    """Where a parameter assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ParameterAssignment:
    """One parameter assignment, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    starts_at: int
    sample_rate: float
    grace_days: int
    schema_version: int
    title: str
    limit: int
    status: ParameterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ParameterAssignmentStatus) -> bool:
        match self.status:
            case ParameterAssignmentStatus.OPEN:
                return next_ == ParameterAssignmentStatus.RESOLVED or next_ == ParameterAssignmentStatus.REOPENED
            case ParameterAssignmentStatus.IN_REVIEW:
                match next_:
                    case ParameterAssignmentStatus.ARCHIVED:
                        return True
                return False
            case ParameterAssignmentStatus.RESOLVED:
                match next_:
                    case ParameterAssignmentStatus.REOPENED | ParameterAssignmentStatus.ARCHIVED:
                        return True
                return False
            case ParameterAssignmentStatus.REOPENED:
                return next_ == ParameterAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ParameterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.schema_version) - float(self.starts_at), 2)

    def copy(self) -> ParameterAssignment:
        return ParameterAssignment(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            title=self.title,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_assignment(code: str, name: str) -> ParameterAssignment:
    """Starts a parameter assignment in status open."""
    return ParameterAssignment(
        code=code,
        name=name,
        model_id="",
        starts_at=0,
        sample_rate=0.0,
        grace_days=0,
        schema_version=0,
        title="",
        limit=0,
        status=ParameterAssignmentStatus.OPEN,
    )


class ParameterAssignmentStore(Protocol):
    """Keeps parameter assignments by code."""

    def find(self, code: str) -> ParameterAssignment | None: ...

    def save(self, item: ParameterAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterAssignment]: ...


@dataclass
class MemoryParameterAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterAssignment]
    order: list[str]

    def find(self, code: str) -> ParameterAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterAssignment) -> None:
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

    def list(self) -> list[ParameterAssignment]:
        out: list[ParameterAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_assignment_store() -> ParameterAssignmentStore:
    return MemoryParameterAssignmentStore(items={}, order=[])


@dataclass
class CachedParameterAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterAssignmentStore
    entries: dict[str, ParameterAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterAssignment]:
        return self.inner.list()


def new_cached_parameter_assignment_store(
    inner: MemoryParameterAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ParameterAssignmentStore:
    return CachedParameterAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ParameterAssignmentQuery:
    """Selects parameter assignments. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterAssignment]) -> list[ParameterAssignment]:
        matched: list[ParameterAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_assignments(
    store: ParameterAssignmentStore,
    query: ParameterAssignmentQuery,
) -> list[ParameterAssignment]:
    return query.apply(store.list())


class ParameterAssignmentModifier(Protocol):
    """One step of the parameter assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterAssignment, value: float) -> float: ...


@dataclass
class CapParameterAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentParameterAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingParameterAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedParameterAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameParameterAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ParameterAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredParameterAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ParameterAssignmentEngine:
    """Runs the parameter assignment steps in order and keeps a trace of each."""

    steps: list[ParameterAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterAssignment) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_assignment_engine(flags: Registry) -> ParameterAssignmentEngine:
    return ParameterAssignmentEngine(
        steps=[CapParameterAssignmentAdjuster(cap=2690.0), PercentParameterAssignmentAdjuster(percent=9.4), RoundingParameterAssignmentAdjuster(step=1.0), FlaggedParameterAssignmentAdjuster(flags=flags, flag="parameter-assignment-adaptive", percent=-6.6), NameParameterAssignmentAdjuster(factors={"retail": 1.26, "central": 0.92}), TieredParameterAssignmentAdjuster(bounds=[2331.0, 8613.0, 8719.0], rates=[0.89, 1.01, 0.91])],
        trace=[],
        floor=0.9,
        ceiling=59377.0,
    )


@dataclass
class ParameterAssignmentView:
    """How screens and exports show a parameter assignment."""

    code: str
    name: str
    model_id: str
    starts_at: str
    sample_rate: str
    grace_days: str
    schema_version: str
    title_text: str
    limit: str
    status_label: str


def to_parameter_assignment_view(item: ParameterAssignment) -> ParameterAssignmentView:
    return ParameterAssignmentView(
        code=item.code,
        name=item.name,
        model_id=item.model_id,
        starts_at=str(item.starts_at),
        sample_rate=format(item.sample_rate, ".2f"),
        grace_days=str(item.grace_days),
        schema_version=str(item.schema_version),
        title_text=truncate(item.title, 64),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_assignment_views(items: list[ParameterAssignment]) -> list[ParameterAssignmentView]:
    views: list[ParameterAssignmentView] = []
    for item in items:
        views.append(to_parameter_assignment_view(item))
    return views


def sum_parameter_assignment_view(view: ParameterAssignmentView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_starts_at) + parsed_sample_rate + float(parsed_grace_days)


@dataclass
class ParameterAssignmentReport:
    """Totals of parameter assignments by name."""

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


def build_parameter_assignment_report(
    title: str,
    items: list[ParameterAssignment],
    clock: Clock,
) -> ParameterAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ParameterAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_parameter_assignment_code(code: str) -> str:
    """Puts a parameter assignment code in its canonical PA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PA-"):
        return clean
    return f"PA-{clean.replace(' ', '-')}"


def probe_parameter_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def parameter_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def parameter_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_notebook_audits_for_assignment(items: list[NotebookAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_parameter_assignments_from_audit(items: list[NotebookAudit]) -> list[ParameterAssignment]:
    out: list[ParameterAssignment] = []
    for item in items:
        derived = new_parameter_assignment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_parameter_assignment(item: ParameterAssignment) -> str:
    return notebook_group_bucket(item.effective_value())
