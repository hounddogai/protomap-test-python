"""Metric templates: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.entry.analysis_entry import AnalysisEntry
from acme_data.domains.experimentation.analysis.entry.analysis_policy import analysis_policy_weight
from acme_data.domains.experimentation.metric.draft.metric_preference import MetricPreference
from acme_data.domains.experimentation.metric.draft.metric_reservation import normalize_metric_reservation_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MetricTemplateStatus(StrEnum):
    """Where a metric template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MetricTemplate:
    """The record of a metric template and its current status."""

    code: str
    name: str
    label: str
    segment: str
    limit: int
    title: str
    floor_value: float
    minimum: float
    attributes: dict[str, str]
    unit: str
    drift: float
    status: MetricTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MetricTemplateStatus) -> bool:
        match self.status:
            case MetricTemplateStatus.CREATED:
                return next_ == MetricTemplateStatus.VALIDATED or next_ == MetricTemplateStatus.RETIRED
            case MetricTemplateStatus.VALIDATED:
                return next_ == MetricTemplateStatus.PUBLISHED or next_ == MetricTemplateStatus.RETIRED
            case MetricTemplateStatus.PUBLISHED:
                return next_ == MetricTemplateStatus.RETIRED
        return False

    def move_to(self, next_: MetricTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.limit) - self.minimum, 2)

    def copy(self) -> MetricTemplate:
        return MetricTemplate(
            code=self.code,
            name=self.name,
            label=self.label,
            segment=self.segment,
            limit=self.limit,
            title=self.title,
            floor_value=self.floor_value,
            minimum=self.minimum,
            attributes=self.attributes,
            unit=self.unit,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_metric_template(code: str, name: str) -> MetricTemplate:
    """Starts a metric template in status created."""
    return MetricTemplate(
        code=code,
        name=name,
        label="",
        segment="",
        limit=0,
        title="",
        floor_value=0.0,
        minimum=0.0,
        attributes={},
        unit="",
        drift=0.0,
        status=MetricTemplateStatus.CREATED,
    )


class MetricTemplateRule(Protocol):
    """A rule a metric template must pass. Check returns its problems, or none."""

    def check(self, item: MetricTemplate) -> list[str]: ...


@dataclass
class MetricTemplateMinimumRangeRule:
    min: float
    max: float

    def check(self, item: MetricTemplate) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class MetricTemplateCodePrefixRule:
    prefix: str

    def check(self, item: MetricTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricTemplateLimitRangeRule:
    min: int
    max: int

    def check(self, item: MetricTemplate) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class MetricTemplateSegmentLengthRule:
    max_length: int

    def check(self, item: MetricTemplate) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricTemplateValidator:
    """Runs every rule of a metric template."""

    rules: list[MetricTemplateRule]

    def validate(self, item: MetricTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_template_validator() -> MetricTemplateValidator:
    return MetricTemplateValidator(
        rules=[MetricTemplateMinimumRangeRule(min=1.1, max=4629.1), MetricTemplateCodePrefixRule(prefix="X"), MetricTemplateLimitRangeRule(min=32, max=3600), MetricTemplateSegmentLengthRule(max_length=64)],
    )


class MetricTemplateStore(Protocol):
    """Keeps metric templates by code."""

    def find(self, code: str) -> MetricTemplate | None: ...

    def save(self, item: MetricTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricTemplate]: ...


@dataclass
class MemoryMetricTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricTemplate]
    order: list[str]

    def find(self, code: str) -> MetricTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricTemplate) -> None:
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

    def list(self) -> list[MetricTemplate]:
        out: list[MetricTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_template_store() -> MetricTemplateStore:
    return MemoryMetricTemplateStore(items={}, order=[])


@dataclass
class CachedMetricTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricTemplateStore
    entries: dict[str, MetricTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricTemplate]:
        return self.inner.list()


def new_cached_metric_template_store(
    inner: MemoryMetricTemplateStore,
    ttl: int,
    clock: Clock,
) -> MetricTemplateStore:
    return CachedMetricTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricTemplateQuery:
    """Selects metric templates. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricTemplate) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricTemplate]) -> list[MetricTemplate]:
        matched: list[MetricTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_templates(store: MetricTemplateStore, query: MetricTemplateQuery) -> list[MetricTemplate]:
    return query.apply(store.list())


class MetricTemplateAdjuster(Protocol):
    """One step of the metric template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricTemplate, value: float) -> float: ...


@dataclass
class RoundingMetricTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMetricTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricTemplateLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: MetricTemplate, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentMetricTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentMetricTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: MetricTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricTemplateEngine:
    """Runs the metric template steps in order and keeps a trace of each."""

    steps: list[MetricTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricTemplate) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[MetricTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_template_engine(flags: Registry) -> MetricTemplateEngine:
    return MetricTemplateEngine(
        steps=[RoundingMetricTemplateAdjuster(step=5.0), FlaggedMetricTemplateAdjuster(flags=flags, flag="metric-template-strict", percent=-5.5), MetricTemplateLimitOffsetAdjuster(weight=1.77), PercentMetricTemplateAdjuster(percent=-4.5), SegmentMetricTemplateAdjuster(factors={"retail": 0.99})],
        trace=[],
        floor=3.8,
        ceiling=35025.7,
    )


@dataclass
class MetricTemplateReport:
    """Totals of metric templates by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_metric_template_report(title: str, items: list[MetricTemplate], clock: Clock) -> MetricTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return MetricTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MetricTemplateWorkflow:
    """Moves metric templates through their life cycle and keeps a journal of what it did."""

    store: MetricTemplateStore
    validator: MetricTemplateValidator
    clock: Clock
    journal: list[str]
    engine: MetricTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric template {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricTemplateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricTemplateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric template {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_metric_template_workflow(
    store: MetricTemplateStore,
    clock: Clock,
    flags: Registry,
) -> MetricTemplateWorkflow:
    return MetricTemplateWorkflow(
        store=store,
        validator=default_metric_template_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_template_engine(flags),
    )


def metric_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def metric_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_metric_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_metric_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_metric_preferences_for_template(items: list[MetricPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_metric_templates_from_preference(items: list[MetricPreference]) -> list[MetricTemplate]:
    out: list[MetricTemplate] = []
    for item in items:
        derived = new_metric_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_metric_template(item: MetricTemplate) -> str:
    return normalize_metric_reservation_code(item.code)


def summarize_analysis_entries_for_template(items: list[AnalysisEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_metric_templates_from_entry(items: list[AnalysisEntry]) -> list[MetricTemplate]:
    out: list[MetricTemplate] = []
    for item in items:
        derived = new_metric_template(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_metric_template(item: MetricTemplate) -> float:
    return analysis_policy_weight(9, True)
