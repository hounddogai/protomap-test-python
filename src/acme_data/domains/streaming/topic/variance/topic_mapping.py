"""Topic mappings: the record, its validation rules, stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.adjustment.lenient_partition_plan_summary import (
    LenientPartitionPlanSummary,
)
from acme_data.domains.streaming.partition_plan.adjustment.partition_plan_summary import (
    partition_plan_summary_weight,
)
from acme_data.domains.streaming.topic.group.global_topic_proposal import global_topic_proposal_weight
from acme_data.domains.streaming.topic.group.topic_policy import TopicPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicMappingStatus(StrEnum):
    """Where a topic mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicMapping:
    """A topic mapping as the topic team keeps it."""

    code: str
    title: str
    ratio: float
    external_ref: str
    approved: bool
    starts_at: int
    retries: int
    floor_value: float
    cost: float
    column: str
    status: TopicMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicMappingStatus) -> bool:
        match self.status:
            case TopicMappingStatus.NEW:
                match next_:
                    case TopicMappingStatus.RUNNING | TopicMappingStatus.DONE:
                        return True
                return False
            case TopicMappingStatus.QUEUED:
                match next_:
                    case TopicMappingStatus.RUNNING | TopicMappingStatus.DONE:
                        return True
                return False
            case TopicMappingStatus.RUNNING:
                match next_:
                    case TopicMappingStatus.DONE | TopicMappingStatus.FAILED:
                        return True
                return False
            case TopicMappingStatus.DONE:
                match next_:
                    case TopicMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(self.ratio * self.floor_value, 2)

    def copy(self) -> TopicMapping:
        return TopicMapping(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            external_ref=self.external_ref,
            approved=self.approved,
            starts_at=self.starts_at,
            retries=self.retries,
            floor_value=self.floor_value,
            cost=self.cost,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_mapping(code: str, title: str) -> TopicMapping:
    """Starts a topic mapping in status new."""
    return TopicMapping(
        code=code,
        title=title,
        ratio=0.0,
        external_ref="",
        approved=False,
        starts_at=0,
        retries=0,
        floor_value=0.0,
        cost=0.0,
        column="",
        status=TopicMappingStatus.NEW,
    )


class TopicMappingRule(Protocol):
    """A rule a topic mapping must pass. Check returns its problems, or none."""

    def check(self, item: TopicMapping) -> list[str]: ...


@dataclass
class TopicMappingCodeLengthRule:
    max_length: int

    def check(self, item: TopicMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicMappingRatioRangeRule:
    min: float
    max: float

    def check(self, item: TopicMapping) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TopicMappingRequiredColumnRule:
    message: str

    def check(self, item: TopicMapping) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicMappingTitleLengthRule:
    max_length: int

    def check(self, item: TopicMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicMappingExternalRefLengthRule:
    max_length: int

    def check(self, item: TopicMapping) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicMappingValidator:
    """Runs every rule of a topic mapping."""

    rules: list[TopicMappingRule]

    def validate(self, item: TopicMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_mapping_validator() -> TopicMappingValidator:
    return TopicMappingValidator(
        rules=[TopicMappingCodeLengthRule(max_length=64), TopicMappingRatioRangeRule(min=4.7, max=1836.0), TopicMappingRequiredColumnRule(message="topic mapping needs a value"), TopicMappingTitleLengthRule(max_length=32), TopicMappingExternalRefLengthRule(max_length=80)],
    )


class TopicMappingStore(Protocol):
    """Keeps topic mappings by code."""

    def find(self, code: str) -> TopicMapping | None: ...

    def save(self, item: TopicMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicMapping]: ...


@dataclass
class MemoryTopicMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicMapping]
    order: list[str]

    def find(self, code: str) -> TopicMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicMapping) -> None:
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

    def list(self) -> list[TopicMapping]:
        out: list[TopicMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_mapping_store() -> TopicMappingStore:
    return MemoryTopicMappingStore(items={}, order=[])


@dataclass
class CachedTopicMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicMappingStore
    entries: dict[str, TopicMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicMapping]:
        return self.inner.list()


def new_cached_topic_mapping_store(inner: MemoryTopicMappingStore, ttl: int, clock: Clock) -> TopicMappingStore:
    return CachedTopicMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicMappingQuery:
    """Selects topic mappings. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicMapping]) -> list[TopicMapping]:
        matched: list[TopicMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_mappings(store: TopicMappingStore, query: TopicMappingQuery) -> list[TopicMapping]:
    return query.apply(store.list())


class TopicMappingAdjuster(Protocol):
    """One step of the topic mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicMapping, value: float) -> float: ...


@dataclass
class MinimumTopicMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTopicMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleTopicMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TopicMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TopicMappingRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: TopicMapping, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class TopicMappingEngine:
    """Runs the topic mapping steps in order and keeps a trace of each."""

    steps: list[TopicMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicMapping) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_mapping_engine() -> TopicMappingEngine:
    return TopicMappingEngine(
        steps=[MinimumTopicMappingAdjuster(minimum=6.4), CapTopicMappingAdjuster(cap=35811.0), TitleTopicMappingAdjuster(factors={"south": 1.01, "north": 1.31, "online": 1.29}), TopicMappingRatioOffsetAdjuster(weight=0.34)],
        trace=[],
        floor=0.8,
        ceiling=86020.8,
    )


@dataclass
class TopicMappingView:
    """How screens and exports show a topic mapping."""

    code_text: str
    title_text: str
    ratio: str
    external_ref_text: str
    approved: str
    starts_at: str
    retries: str
    floor_value_text: str
    cost: str
    column: str
    status_label: str


def to_topic_mapping_view(item: TopicMapping) -> TopicMappingView:
    return TopicMappingView(
        code_text=item.code,
        title_text=truncate(item.title, 40),
        ratio=format(item.ratio, ".2f"),
        external_ref_text=truncate(item.external_ref, 64),
        approved=f"{item.approved}",
        starts_at=str(item.starts_at),
        retries=str(item.retries),
        floor_value_text=format(item.floor_value, ".2f"),
        cost=format(item.cost, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_topic_mapping_views(items: list[TopicMapping]) -> list[TopicMappingView]:
    views: list[TopicMappingView] = []
    for item in items:
        views.append(to_topic_mapping_view(item))
    return views


def sum_topic_mapping_view(view: TopicMappingView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_starts_at = int(view.starts_at)
    parsed_retries = int(view.retries)
    return parsed_ratio + float(parsed_starts_at) + float(parsed_retries)


@dataclass
class TopicMappingReport:
    """Totals of topic mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_topic_mapping_report(title: str, items: list[TopicMapping], clock: Clock) -> TopicMappingReport:
    groups: dict[str, list[TopicMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return TopicMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_topic_mapping_code(code: str) -> str:
    """Puts a topic mapping code in its canonical TM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TM-"):
        return clean
    return f"TM-{clean.replace(' ', '-')}"


def topic_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def topic_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89876.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89876.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_topic_policies_for_mapping(items: list[TopicPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_topic_mappings_from_policy(items: list[TopicPolicy]) -> list[TopicMapping]:
    out: list[TopicMapping] = []
    for item in items:
        derived = new_topic_mapping(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_topic_mapping(item: TopicMapping) -> float:
    return global_topic_proposal_weight(6, True)


def summarize_lenient_partition_plan_summaries_for_mapping(
    items: list[LenientPartitionPlanSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_topic_mappings_from_summary(items: list[LenientPartitionPlanSummary]) -> list[TopicMapping]:
    out: list[TopicMapping] = []
    for item in items:
        derived = new_topic_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_topic_mapping_extra(item: TopicMapping) -> float:
    return partition_plan_summary_weight(3, True)
