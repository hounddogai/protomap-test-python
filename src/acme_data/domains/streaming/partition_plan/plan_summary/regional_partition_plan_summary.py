"""Regional partition plan summaries: the record, its validation rules, stores, calculation, views, reports, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.record_item.topic_milestone import (
    TopicMilestone,
    normalize_topic_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalPartitionPlanSummaryStatus(StrEnum):
    """Where a regional partition plan summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalPartitionPlanSummary:
    """A regional partition plan summary as the partition plan team keeps it."""

    code: str
    name: str
    feature_name: str
    column: str
    sample_rate: float
    ends_at: int
    revision: int
    owner_id: str
    status: RegionalPartitionPlanSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPartitionPlanSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalPartitionPlanSummaryStatus) -> bool:
        match self.status:
            case RegionalPartitionPlanSummaryStatus.PROPOSED:
                return next_ == RegionalPartitionPlanSummaryStatus.REJECTED
            case RegionalPartitionPlanSummaryStatus.APPROVED:
                match next_:
                    case RegionalPartitionPlanSummaryStatus.REJECTED | RegionalPartitionPlanSummaryStatus.WITHDRAWN:
                        return True
                return False
            case RegionalPartitionPlanSummaryStatus.REJECTED:
                match next_:
                    case RegionalPartitionPlanSummaryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalPartitionPlanSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional partition plan summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'regional partition plan summary'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.revision) + float(self.ends_at), 2)

    def copy(self) -> RegionalPartitionPlanSummary:
        return RegionalPartitionPlanSummary(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            column=self.column,
            sample_rate=self.sample_rate,
            ends_at=self.ends_at,
            revision=self.revision,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_partition_plan_summary(code: str, name: str) -> RegionalPartitionPlanSummary:
    """Starts a regional partition plan summary in status proposed."""
    return RegionalPartitionPlanSummary(
        code=code,
        name=name,
        feature_name="",
        column="",
        sample_rate=0.0,
        ends_at=0,
        revision=0,
        owner_id="",
        status=RegionalPartitionPlanSummaryStatus.PROPOSED,
    )


class RegionalPartitionPlanSummaryRule(Protocol):
    """A rule a regional partition plan summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPartitionPlanSummary) -> list[str]: ...


@dataclass
class RegionalPartitionPlanSummaryRequiredNameRule:
    message: str

    def check(self, item: RegionalPartitionPlanSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanSummaryRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalPartitionPlanSummary) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class RegionalPartitionPlanSummaryAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: RegionalPartitionPlanSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is duplicated"]
        return []


@dataclass
class RegionalPartitionPlanSummaryFeatureNameLengthRule:
    max_length: int

    def check(self, item: RegionalPartitionPlanSummary) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalPartitionPlanSummaryCodePrefixRule:
    prefix: str

    def check(self, item: RegionalPartitionPlanSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalPartitionPlanSummaryRequiredCodeRule:
    message: str

    def check(self, item: RegionalPartitionPlanSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanSummaryValidator:
    """Runs every rule of a regional partition plan summary."""

    rules: list[RegionalPartitionPlanSummaryRule]

    def validate(self, item: RegionalPartitionPlanSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalPartitionPlanSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPartitionPlanSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_partition_plan_summary_validator() -> RegionalPartitionPlanSummaryValidator:
    return RegionalPartitionPlanSummaryValidator(
        rules=[RegionalPartitionPlanSummaryRequiredNameRule(message="regional partition plan summary needs a value"), RegionalPartitionPlanSummaryRevisionRangeRule(min=1000, max=3600), RegionalPartitionPlanSummaryAllowedOwnerIdRule(allowed=["fallback", "fallback"]), RegionalPartitionPlanSummaryFeatureNameLengthRule(max_length=80), RegionalPartitionPlanSummaryCodePrefixRule(prefix="OPS"), RegionalPartitionPlanSummaryRequiredCodeRule(message="regional partition plan summary needs this field")],
    )


class RegionalPartitionPlanSummaryStore(Protocol):
    """Keeps regional partition plan summaries by code."""

    def find(self, code: str) -> RegionalPartitionPlanSummary | None: ...

    def save(self, item: RegionalPartitionPlanSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalPartitionPlanSummary]: ...


@dataclass
class MemoryRegionalPartitionPlanSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalPartitionPlanSummary]
    order: list[str]

    def find(self, code: str) -> RegionalPartitionPlanSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalPartitionPlanSummary) -> None:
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

    def list(self) -> list[RegionalPartitionPlanSummary]:
        out: list[RegionalPartitionPlanSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_partition_plan_summary_store() -> RegionalPartitionPlanSummaryStore:
    return MemoryRegionalPartitionPlanSummaryStore(items={}, order=[])


@dataclass
class CachedRegionalPartitionPlanSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalPartitionPlanSummaryStore
    entries: dict[str, RegionalPartitionPlanSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalPartitionPlanSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalPartitionPlanSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalPartitionPlanSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalPartitionPlanSummary]:
        return self.inner.list()


def new_cached_regional_partition_plan_summary_store(
    inner: MemoryRegionalPartitionPlanSummaryStore,
    ttl: int,
    clock: Clock,
) -> RegionalPartitionPlanSummaryStore:
    return CachedRegionalPartitionPlanSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalPartitionPlanSummaryQuery:
    """Selects regional partition plan summaries. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalPartitionPlanSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalPartitionPlanSummary]) -> list[RegionalPartitionPlanSummary]:
        matched: list[RegionalPartitionPlanSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_partition_plan_summaries(
    store: RegionalPartitionPlanSummaryStore,
    query: RegionalPartitionPlanSummaryQuery,
) -> list[RegionalPartitionPlanSummary]:
    return query.apply(store.list())


class RegionalPartitionPlanSummaryAdjuster(Protocol):
    """One step of the regional partition plan summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalPartitionPlanSummary, value: float) -> float: ...


@dataclass
class NameRegionalPartitionPlanSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalPartitionPlanSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalPartitionPlanSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalPartitionPlanSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalPartitionPlanSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalPartitionPlanSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalPartitionPlanSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalPartitionPlanSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalPartitionPlanSummaryEngine:
    """Runs the regional partition plan summary steps in order and keeps a trace of each."""

    steps: list[RegionalPartitionPlanSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalPartitionPlanSummary) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[RegionalPartitionPlanSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_partition_plan_summary_engine() -> RegionalPartitionPlanSummaryEngine:
    return RegionalPartitionPlanSummaryEngine(
        steps=[NameRegionalPartitionPlanSummaryAdjuster(factors={"south": 0.74}), CapRegionalPartitionPlanSummaryAdjuster(cap=3789.0), MinimumRegionalPartitionPlanSummaryAdjuster(minimum=27.1), RoundingRegionalPartitionPlanSummaryAdjuster(step=0.1)],
        trace=[],
        floor=4.8,
        ceiling=20983.2,
    )


@dataclass
class RegionalPartitionPlanSummaryView:
    """How screens and exports show a regional partition plan summary."""

    code_text: str
    name: str
    feature_name_text: str
    column: str
    sample_rate_text: str
    ends_at: str
    revision: str
    owner_id: str
    status_label: str


def to_regional_partition_plan_summary_view(item: RegionalPartitionPlanSummary) -> RegionalPartitionPlanSummaryView:
    return RegionalPartitionPlanSummaryView(
        code_text=truncate(item.code, 40),
        name=item.name,
        feature_name_text=truncate(item.feature_name, 80),
        column=truncate(item.column, 120),
        sample_rate_text=format(item.sample_rate, ".2f"),
        ends_at=str(item.ends_at),
        revision=str(item.revision),
        owner_id=truncate(item.owner_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_partition_plan_summary_views(
    items: list[RegionalPartitionPlanSummary],
) -> list[RegionalPartitionPlanSummaryView]:
    views: list[RegionalPartitionPlanSummaryView] = []
    for item in items:
        views.append(to_regional_partition_plan_summary_view(item))
    return views


def sum_regional_partition_plan_summary_view(view: RegionalPartitionPlanSummaryView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_ends_at = int(view.ends_at)
    parsed_revision = int(view.revision)
    return parsed_sample_rate + float(parsed_ends_at) + float(parsed_revision)


@dataclass
class RegionalPartitionPlanSummaryReport:
    """Totals of regional partition plan summaries by name."""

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


def build_regional_partition_plan_summary_report(
    title: str,
    items: list[RegionalPartitionPlanSummary],
    clock: Clock,
) -> RegionalPartitionPlanSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalPartitionPlanSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_partition_plan_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_regional_partition_plan_summary(score: float) -> str:
    """Names the band a regional partition plan summary score falls in."""
    if score < 13.9:
        return "ok"
    if score < 30.2:
        return "elevated"
    if score < 30.8:
        return "critical"
    if score < 94.7:
        return "minimal"
    return "watch"


def merge_regional_partition_plan_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_partition_plan_summary_code(code: str) -> str:
    """Puts a regional partition plan summary code in its canonical RPPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPPS-"):
        return clean
    return f"RPPS-{clean.replace(' ', '-')}"


def summarize_topic_milestones_for_summary(items: list[TopicMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_regional_partition_plan_summaries_from_milestone(
    items: list[TopicMilestone],
) -> list[RegionalPartitionPlanSummary]:
    out: list[RegionalPartitionPlanSummary] = []
    for item in items:
        derived = new_regional_partition_plan_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_regional_partition_plan_summary(item: RegionalPartitionPlanSummary) -> str:
    return normalize_topic_milestone_code(item.code)
