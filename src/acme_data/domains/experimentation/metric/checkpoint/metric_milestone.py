"""Metric milestones: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.audit.seasonal_guardrail_audit import SeasonalGuardrailAudit
from acme_data.domains.experimentation.guardrail.audit.weighted_guardrail_segment import (
    weighted_guardrail_segment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricMilestoneStatus(StrEnum):
    """Where a metric milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MetricMilestone:
    """The record of a metric milestone and its current status."""

    code: str
    title: str
    maximum: float
    limit: int
    feature_name: str
    margin: float
    status: MetricMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MetricMilestoneStatus) -> bool:
        match self.status:
            case MetricMilestoneStatus.PLANNED:
                return next_ == MetricMilestoneStatus.SCHEDULED
            case MetricMilestoneStatus.SCHEDULED:
                return next_ == MetricMilestoneStatus.COMPLETED
            case MetricMilestoneStatus.IN_PROGRESS:
                match next_:
                    case MetricMilestoneStatus.CANCELLED:
                        return True
                return False
            case MetricMilestoneStatus.COMPLETED:
                return next_ == MetricMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: MetricMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(self.maximum * self.margin, 2)

    def copy(self) -> MetricMilestone:
        return MetricMilestone(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            limit=self.limit,
            feature_name=self.feature_name,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_milestone(code: str, title: str) -> MetricMilestone:
    """Starts a metric milestone in status planned."""
    return MetricMilestone(
        code=code,
        title=title,
        maximum=0.0,
        limit=0,
        feature_name="",
        margin=0.0,
        status=MetricMilestoneStatus.PLANNED,
    )


class MetricMilestoneRule(Protocol):
    """A rule a metric milestone must pass. Check returns its problems, or none."""

    def check(self, item: MetricMilestone) -> list[str]: ...


@dataclass
class MetricMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: MetricMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricMilestoneRequiredFeatureNameRule:
    message: str

    def check(self, item: MetricMilestone) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricMilestoneMaximumRangeRule:
    min: float
    max: float

    def check(self, item: MetricMilestone) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: MetricMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: MetricMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricMilestoneValidator:
    """Runs every rule of a metric milestone."""

    rules: list[MetricMilestoneRule]

    def validate(self, item: MetricMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_milestone_validator() -> MetricMilestoneValidator:
    return MetricMilestoneValidator(
        rules=[MetricMilestoneCodeLengthRule(max_length=86400), MetricMilestoneRequiredFeatureNameRule(message="metric milestone needs an entry"), MetricMilestoneMaximumRangeRule(min=9.2, max=3913.6), MetricMilestoneTitleLengthRule(max_length=3600), MetricMilestoneCodePrefixRule(prefix="Q")],
    )


class MetricMilestoneStore(Protocol):
    """Keeps metric milestones by code."""

    def find(self, code: str) -> MetricMilestone | None: ...

    def save(self, item: MetricMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricMilestone]: ...


@dataclass
class MemoryMetricMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricMilestone]
    order: list[str]

    def find(self, code: str) -> MetricMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricMilestone) -> None:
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

    def list(self) -> list[MetricMilestone]:
        out: list[MetricMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_milestone_store() -> MetricMilestoneStore:
    return MemoryMetricMilestoneStore(items={}, order=[])


@dataclass
class CachedMetricMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricMilestoneStore
    entries: dict[str, MetricMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricMilestone]:
        return self.inner.list()


def new_cached_metric_milestone_store(
    inner: MemoryMetricMilestoneStore,
    ttl: int,
    clock: Clock,
) -> MetricMilestoneStore:
    return CachedMetricMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricMilestoneQuery:
    """Selects metric milestones. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricMilestone]) -> list[MetricMilestone]:
        matched: list[MetricMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_milestones(store: MetricMilestoneStore, query: MetricMilestoneQuery) -> list[MetricMilestone]:
    return query.apply(store.list())


class MetricMilestoneFactor(Protocol):
    """One step of the metric milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricMilestone, value: float) -> float: ...


@dataclass
class PercentMetricMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMetricMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricMilestoneLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: MetricMilestone, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RoundingMetricMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMetricMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleMetricMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MetricMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricMilestoneEngine:
    """Runs the metric milestone steps in order and keeps a trace of each."""

    steps: list[MetricMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricMilestone) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_milestone_engine(flags: Registry) -> MetricMilestoneEngine:
    return MetricMilestoneEngine(
        steps=[PercentMetricMilestoneAdjuster(percent=15.1), FlaggedMetricMilestoneAdjuster(flags=flags, flag="metric-milestone-batched", percent=5.2), MetricMilestoneLimitOffsetAdjuster(weight=0.91), RoundingMetricMilestoneAdjuster(step=5.0), MinimumMetricMilestoneAdjuster(minimum=23.9), TitleMetricMilestoneAdjuster(factors={"east": 0.79, "north": 1.34, "retail": 0.8})],
        trace=[],
        floor=4.8,
        ceiling=52153.3,
    )


@dataclass
class MetricMilestoneView:
    """How screens and exports show a metric milestone."""

    code_text: str
    title_text: str
    maximum: str
    limit: str
    feature_name: str
    margin_text: str
    status_label: str


def to_metric_milestone_view(item: MetricMilestone) -> MetricMilestoneView:
    return MetricMilestoneView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        maximum=format(item.maximum, ".2f"),
        limit=str(item.limit),
        feature_name=item.feature_name,
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_milestone_views(items: list[MetricMilestone]) -> list[MetricMilestoneView]:
    views: list[MetricMilestoneView] = []
    for item in items:
        views.append(to_metric_milestone_view(item))
    return views


def sum_metric_milestone_view(view: MetricMilestoneView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_limit = int(view.limit)
    parsed_margin = float(view.margin_text)
    return parsed_maximum + float(parsed_limit) + parsed_margin


@dataclass
class MetricMilestoneManager:
    """Moves metric milestones through their life cycle and keeps a journal of what it did."""

    store: MetricMilestoneStore
    validator: MetricMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: MetricMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_milestone_manager(
    store: MetricMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> MetricMilestoneManager:
    return MetricMilestoneManager(
        store=store,
        validator=default_metric_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_milestone_engine(flags),
    )


def normalize_metric_milestone_code(code: str) -> str:
    """Puts a metric milestone code in its canonical MM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MM-"):
        return clean
    return f"MM-{clean.replace(' ', '-')}"


def metric_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_metric_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def metric_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_seasonal_guardrail_audits_for_milestone(items: list[SeasonalGuardrailAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_metric_milestones_from_audit(items: list[SeasonalGuardrailAudit]) -> list[MetricMilestone]:
    out: list[MetricMilestone] = []
    for item in items:
        derived = new_metric_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_metric_milestone(item: MetricMilestone) -> float:
    return weighted_guardrail_segment_weight(6, True)
