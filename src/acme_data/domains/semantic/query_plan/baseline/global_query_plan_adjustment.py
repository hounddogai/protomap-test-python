"""Global query plan adjustments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalQueryPlanAdjustmentStatus(StrEnum):
    """Where a global query plan adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalQueryPlanAdjustment:
    """A global query plan adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    archived: bool
    priority: int
    channel: str
    drift: float
    sequence: int
    discount: float
    summary: str
    pinned: bool
    status: GlobalQueryPlanAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryPlanAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryPlanAdjustmentStatus) -> bool:
        match self.status:
            case GlobalQueryPlanAdjustmentStatus.OPEN:
                return next_ == GlobalQueryPlanAdjustmentStatus.ARCHIVED
            case GlobalQueryPlanAdjustmentStatus.IN_REVIEW:
                return next_ == GlobalQueryPlanAdjustmentStatus.REOPENED
            case GlobalQueryPlanAdjustmentStatus.RESOLVED:
                match next_:
                    case GlobalQueryPlanAdjustmentStatus.REOPENED:
                        return True
                return False
            case GlobalQueryPlanAdjustmentStatus.REOPENED:
                return next_ == GlobalQueryPlanAdjustmentStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalQueryPlanAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query plan adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.drift + float(self.priority), 2)

    def copy(self) -> GlobalQueryPlanAdjustment:
        return GlobalQueryPlanAdjustment(
            code=self.code,
            title=self.title,
            weight=self.weight,
            archived=self.archived,
            priority=self.priority,
            channel=self.channel,
            drift=self.drift,
            sequence=self.sequence,
            discount=self.discount,
            summary=self.summary,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_query_plan_adjustment(code: str, title: str) -> GlobalQueryPlanAdjustment:
    """Starts a global query plan adjustment in status open."""
    return GlobalQueryPlanAdjustment(
        code=code,
        title=title,
        weight=0.0,
        archived=False,
        priority=0,
        channel="",
        drift=0.0,
        sequence=0,
        discount=0.0,
        summary="",
        pinned=False,
        status=GlobalQueryPlanAdjustmentStatus.OPEN,
    )


class GlobalQueryPlanAdjustmentRule(Protocol):
    """A rule a global query plan adjustment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryPlanAdjustment) -> list[str]: ...


@dataclass
class GlobalQueryPlanAdjustmentChannelLengthRule:
    max_length: int

    def check(self, item: GlobalQueryPlanAdjustment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryPlanAdjustmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalQueryPlanAdjustment) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalQueryPlanAdjustmentAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: GlobalQueryPlanAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is blocked"]
        return []


@dataclass
class GlobalQueryPlanAdjustmentSummaryLengthRule:
    max_length: int

    def check(self, item: GlobalQueryPlanAdjustment) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryPlanAdjustmentValidator:
    """Runs every rule of a global query plan adjustment."""

    rules: list[GlobalQueryPlanAdjustmentRule]

    def validate(self, item: GlobalQueryPlanAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalQueryPlanAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryPlanAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_plan_adjustment_validator() -> GlobalQueryPlanAdjustmentValidator:
    return GlobalQueryPlanAdjustmentValidator(
        rules=[GlobalQueryPlanAdjustmentChannelLengthRule(max_length=3600), GlobalQueryPlanAdjustmentDriftRangeRule(min=9.5, max=2237.0), GlobalQueryPlanAdjustmentAllowedSummaryRule(allowed=[]), GlobalQueryPlanAdjustmentSummaryLengthRule(max_length=3600)],
    )


class GlobalQueryPlanAdjustmentStore(Protocol):
    """Keeps global query plan adjustments by code."""

    def find(self, code: str) -> GlobalQueryPlanAdjustment | None: ...

    def save(self, item: GlobalQueryPlanAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryPlanAdjustment]: ...


@dataclass
class MemoryGlobalQueryPlanAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryPlanAdjustment]
    order: list[str]

    def find(self, code: str) -> GlobalQueryPlanAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryPlanAdjustment) -> None:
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

    def list(self) -> list[GlobalQueryPlanAdjustment]:
        out: list[GlobalQueryPlanAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_plan_adjustment_store() -> GlobalQueryPlanAdjustmentStore:
    return MemoryGlobalQueryPlanAdjustmentStore(items={}, order=[])


@dataclass
class CachedGlobalQueryPlanAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryPlanAdjustmentStore
    entries: dict[str, GlobalQueryPlanAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryPlanAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryPlanAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryPlanAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryPlanAdjustment]:
        return self.inner.list()


def new_cached_global_query_plan_adjustment_store(
    inner: MemoryGlobalQueryPlanAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryPlanAdjustmentStore:
    return CachedGlobalQueryPlanAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryPlanAdjustmentQuery:
    """Selects global query plan adjustments. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryPlanAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryPlanAdjustment]) -> list[GlobalQueryPlanAdjustment]:
        matched: list[GlobalQueryPlanAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_plan_adjustments(
    store: GlobalQueryPlanAdjustmentStore,
    query: GlobalQueryPlanAdjustmentQuery,
) -> list[GlobalQueryPlanAdjustment]:
    return query.apply(store.list())


class GlobalQueryPlanAdjustmentFactor(Protocol):
    """One step of the global query plan adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryPlanAdjustment, value: float) -> float: ...


@dataclass
class RoundingGlobalQueryPlanAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalQueryPlanAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalQueryPlanAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalQueryPlanAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalQueryPlanAdjustmentDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: GlobalQueryPlanAdjustment, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapGlobalQueryPlanAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQueryPlanAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalQueryPlanAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalQueryPlanAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalQueryPlanAdjustmentEngine:
    """Runs the global query plan adjustment steps in order and keeps a trace of each."""

    steps: list[GlobalQueryPlanAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalQueryPlanAdjustment) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalQueryPlanAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_query_plan_adjustment_engine() -> GlobalQueryPlanAdjustmentEngine:
    return GlobalQueryPlanAdjustmentEngine(
        steps=[RoundingGlobalQueryPlanAdjustmentAdjuster(step=0.1), PercentGlobalQueryPlanAdjustmentAdjuster(percent=5.5), GlobalQueryPlanAdjustmentDriftOffsetAdjuster(weight=1.14), CapGlobalQueryPlanAdjustmentAdjuster(cap=35395.0), MinimumGlobalQueryPlanAdjustmentAdjuster(minimum=25.6)],
        trace=[],
        floor=3.8,
        ceiling=79344.7,
    )


@dataclass
class GlobalQueryPlanAdjustmentView:
    """How screens and exports show a global query plan adjustment."""

    code_text: str
    title: str
    weight_text: str
    archived: str
    priority: str
    channel: str
    drift: str
    sequence: str
    discount: str
    summary: str
    pinned: str
    status_label: str


def to_global_query_plan_adjustment_view(item: GlobalQueryPlanAdjustment) -> GlobalQueryPlanAdjustmentView:
    return GlobalQueryPlanAdjustmentView(
        code_text=truncate(item.code, 64),
        title=item.title,
        weight_text=format(item.weight, ".2f"),
        archived=f"{item.archived}",
        priority=str(item.priority),
        channel=truncate(item.channel, 40),
        drift=format(item.drift, ".2f"),
        sequence=str(item.sequence),
        discount=format(item.discount, ".2f"),
        summary=truncate(item.summary, 64),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_global_query_plan_adjustment_views(
    items: list[GlobalQueryPlanAdjustment],
) -> list[GlobalQueryPlanAdjustmentView]:
    views: list[GlobalQueryPlanAdjustmentView] = []
    for item in items:
        views.append(to_global_query_plan_adjustment_view(item))
    return views


def sum_global_query_plan_adjustment_view(view: GlobalQueryPlanAdjustmentView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_priority = int(view.priority)
    parsed_drift = float(view.drift)
    return parsed_weight + float(parsed_priority) + parsed_drift


@dataclass
class GlobalQueryPlanAdjustmentReport:
    """Totals of global query plan adjustments by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_global_query_plan_adjustment_report(
    title: str,
    items: list[GlobalQueryPlanAdjustment],
    clock: Clock,
) -> GlobalQueryPlanAdjustmentReport:
    groups: dict[str, list[GlobalQueryPlanAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalQueryPlanAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return GlobalQueryPlanAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_query_plan_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_global_query_plan_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_query_plan_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64414.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64414.0:
            break
        spent += amount
        accepted += 1
    return accepted
