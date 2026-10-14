"""Scheduled guardrail summaries: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledGuardrailSummaryStatus(StrEnum):
    """Where a scheduled guardrail summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledGuardrailSummary:
    """A scheduled guardrail summary. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    schema_version: int
    cost: float
    description: str
    limit: int
    status: ScheduledGuardrailSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledGuardrailSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledGuardrailSummaryStatus) -> bool:
        match self.status:
            case ScheduledGuardrailSummaryStatus.PLANNED:
                match next_:
                    case ScheduledGuardrailSummaryStatus.SCHEDULED:
                        return True
                return False
            case ScheduledGuardrailSummaryStatus.SCHEDULED:
                return next_ == ScheduledGuardrailSummaryStatus.IN_PROGRESS
            case ScheduledGuardrailSummaryStatus.IN_PROGRESS:
                return next_ == ScheduledGuardrailSummaryStatus.CANCELLED
            case ScheduledGuardrailSummaryStatus.COMPLETED:
                match next_:
                    case ScheduledGuardrailSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledGuardrailSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled guardrail summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.schema_version) * float(self.limit), 2)

    def copy(self) -> ScheduledGuardrailSummary:
        return ScheduledGuardrailSummary(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            schema_version=self.schema_version,
            cost=self.cost,
            description=self.description,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_guardrail_summary(code: str, label: str) -> ScheduledGuardrailSummary:
    """Starts a scheduled guardrail summary in status planned."""
    return ScheduledGuardrailSummary(
        code=code,
        label=label,
        duration_minutes=0,
        schema_version=0,
        cost=0.0,
        description="",
        limit=0,
        status=ScheduledGuardrailSummaryStatus.PLANNED,
    )


class ScheduledGuardrailSummaryRule(Protocol):
    """A rule a scheduled guardrail summary must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledGuardrailSummary) -> list[str]: ...


@dataclass
class ScheduledGuardrailSummaryLimitRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledGuardrailSummary) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledGuardrailSummaryRequiredLabelRule:
    message: str

    def check(self, item: ScheduledGuardrailSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledGuardrailSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledGuardrailSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledGuardrailSummaryCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledGuardrailSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGuardrailSummarySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledGuardrailSummary) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ScheduledGuardrailSummaryValidator:
    """Runs every rule of a scheduled guardrail summary."""

    rules: list[ScheduledGuardrailSummaryRule]

    def validate(self, item: ScheduledGuardrailSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledGuardrailSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledGuardrailSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_guardrail_summary_validator() -> ScheduledGuardrailSummaryValidator:
    return ScheduledGuardrailSummaryValidator(
        rules=[ScheduledGuardrailSummaryLimitRangeRule(min=16, max=255), ScheduledGuardrailSummaryRequiredLabelRule(message="scheduled guardrail summary needs this field"), ScheduledGuardrailSummaryCodePrefixRule(prefix="REF"), ScheduledGuardrailSummaryCodeLengthRule(max_length=120), ScheduledGuardrailSummarySchemaVersionRangeRule(min=80, max=3600)],
    )


class ScheduledGuardrailSummaryStore(Protocol):
    """Keeps scheduled guardrail summaries by code."""

    def find(self, code: str) -> ScheduledGuardrailSummary | None: ...

    def save(self, item: ScheduledGuardrailSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledGuardrailSummary]: ...


@dataclass
class MemoryScheduledGuardrailSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledGuardrailSummary]
    order: list[str]

    def find(self, code: str) -> ScheduledGuardrailSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledGuardrailSummary) -> None:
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

    def list(self) -> list[ScheduledGuardrailSummary]:
        out: list[ScheduledGuardrailSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_guardrail_summary_store() -> ScheduledGuardrailSummaryStore:
    return MemoryScheduledGuardrailSummaryStore(items={}, order=[])


@dataclass
class CachedScheduledGuardrailSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledGuardrailSummaryStore
    entries: dict[str, ScheduledGuardrailSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledGuardrailSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledGuardrailSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledGuardrailSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledGuardrailSummary]:
        return self.inner.list()


def new_cached_scheduled_guardrail_summary_store(
    inner: MemoryScheduledGuardrailSummaryStore,
    ttl: int,
    clock: Clock,
) -> ScheduledGuardrailSummaryStore:
    return CachedScheduledGuardrailSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledGuardrailSummaryQuery:
    """Selects scheduled guardrail summaries. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledGuardrailSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledGuardrailSummary]) -> list[ScheduledGuardrailSummary]:
        matched: list[ScheduledGuardrailSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_guardrail_summaries(
    store: ScheduledGuardrailSummaryStore,
    query: ScheduledGuardrailSummaryQuery,
) -> list[ScheduledGuardrailSummary]:
    return query.apply(store.list())


class ScheduledGuardrailSummaryFactor(Protocol):
    """One step of the scheduled guardrail summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledGuardrailSummary, value: float) -> float: ...


@dataclass
class PercentScheduledGuardrailSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledGuardrailSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledGuardrailSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledGuardrailSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledGuardrailSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledGuardrailSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedScheduledGuardrailSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledGuardrailSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledGuardrailSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledGuardrailSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledGuardrailSummaryEngine:
    """Runs the scheduled guardrail summary steps in order and keeps a trace of each."""

    steps: list[ScheduledGuardrailSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledGuardrailSummary) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledGuardrailSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_guardrail_summary_engine(flags: Registry) -> ScheduledGuardrailSummaryEngine:
    return ScheduledGuardrailSummaryEngine(
        steps=[PercentScheduledGuardrailSummaryAdjuster(percent=-17.9), RoundingScheduledGuardrailSummaryAdjuster(step=0.25), TieredScheduledGuardrailSummaryAdjuster(bounds=[296.0, 4801.0, 5871.0], rates=[1.05, 1.08, 0.83]), FlaggedScheduledGuardrailSummaryAdjuster(flags=flags, flag="scheduled-guardrail-summary-fallback", percent=8.8), CapScheduledGuardrailSummaryAdjuster(cap=4506.0)],
        trace=[],
        floor=3.2,
        ceiling=89315.3,
    )


@dataclass
class ScheduledGuardrailSummaryView:
    """How screens and exports show a scheduled guardrail summary."""

    code: str
    label: str
    duration_minutes: str
    schema_version: str
    cost: str
    description: str
    limit: str
    status_label: str


def to_scheduled_guardrail_summary_view(item: ScheduledGuardrailSummary) -> ScheduledGuardrailSummaryView:
    return ScheduledGuardrailSummaryView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        schema_version=str(item.schema_version),
        cost=format(item.cost, ".2f"),
        description=item.description,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_guardrail_summary_views(
    items: list[ScheduledGuardrailSummary],
) -> list[ScheduledGuardrailSummaryView]:
    views: list[ScheduledGuardrailSummaryView] = []
    for item in items:
        views.append(to_scheduled_guardrail_summary_view(item))
    return views


def sum_scheduled_guardrail_summary_view(view: ScheduledGuardrailSummaryView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_schema_version = int(view.schema_version)
    parsed_cost = float(view.cost)
    return float(parsed_duration_minutes) + float(parsed_schema_version) + parsed_cost


@dataclass
class ScheduledGuardrailSummaryReport:
    """Totals of scheduled guardrail summaries by label."""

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


def build_scheduled_guardrail_summary_report(
    title: str,
    items: list[ScheduledGuardrailSummary],
    clock: Clock,
) -> ScheduledGuardrailSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledGuardrailSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_guardrail_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42309.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42309.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_guardrail_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_guardrail_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_guardrail_summary(score: float) -> str:
    """Names the band a scheduled guardrail summary score falls in."""
    if score < 10.4:
        return "critical"
    if score < 76.4:
        return "watch"
    if score < 98.7:
        return "low"
    return "ok"
