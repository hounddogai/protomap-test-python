"""Experiment templates: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.schedule.batched_guardrail_request import BatchedGuardrailRequest
from acme_data.domains.experimentation.guardrail.schedule.strict_guardrail_schedule import (
    normalize_strict_guardrail_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentTemplateStatus(StrEnum):
    """Where a experiment template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentTemplate:
    """A experiment template. Its code is unique within a tenant."""

    code: str
    label: str
    amount: float
    notes: str
    pinned: bool
    status: ExperimentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentTemplateStatus) -> bool:
        match self.status:
            case ExperimentTemplateStatus.PLANNED:
                return next_ == ExperimentTemplateStatus.SCHEDULED or next_ == ExperimentTemplateStatus.COMPLETED
            case ExperimentTemplateStatus.SCHEDULED:
                return next_ == ExperimentTemplateStatus.COMPLETED or next_ == ExperimentTemplateStatus.CANCELLED
            case ExperimentTemplateStatus.IN_PROGRESS:
                match next_:
                    case ExperimentTemplateStatus.COMPLETED | ExperimentTemplateStatus.CANCELLED:
                        return True
                return False
            case ExperimentTemplateStatus.COMPLETED:
                match next_:
                    case ExperimentTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ExperimentTemplate:
        return ExperimentTemplate(
            code=self.code,
            label=self.label,
            amount=self.amount,
            notes=self.notes,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_template(code: str, label: str) -> ExperimentTemplate:
    """Starts a experiment template in status planned."""
    return ExperimentTemplate(
        code=code,
        label=label,
        amount=0.0,
        notes="",
        pinned=False,
        status=ExperimentTemplateStatus.PLANNED,
    )


class ExperimentTemplateRule(Protocol):
    """A rule a experiment template must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentTemplate) -> list[str]: ...


@dataclass
class ExperimentTemplateLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentTemplateRequiredCodeRule:
    message: str

    def check(self, item: ExperimentTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentTemplateNotesLengthRule:
    max_length: int

    def check(self, item: ExperimentTemplate) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentTemplateRequiredLabelRule:
    message: str

    def check(self, item: ExperimentTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentTemplateAmountRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentTemplate) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentTemplateRequiredNotesRule:
    message: str

    def check(self, item: ExperimentTemplate) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentTemplateValidator:
    """Runs every rule of a experiment template."""

    rules: list[ExperimentTemplateRule]

    def validate(self, item: ExperimentTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_template_validator() -> ExperimentTemplateValidator:
    return ExperimentTemplateValidator(
        rules=[ExperimentTemplateLabelLengthRule(max_length=255), ExperimentTemplateRequiredCodeRule(message="experiment template needs a value"), ExperimentTemplateNotesLengthRule(max_length=16), ExperimentTemplateRequiredLabelRule(message="experiment template needs an entry"), ExperimentTemplateAmountRangeRule(min=2.1, max=4616.4), ExperimentTemplateRequiredNotesRule(message="experiment template needs an entry")],
    )


class ExperimentTemplateStore(Protocol):
    """Keeps experiment templates by code."""

    def find(self, code: str) -> ExperimentTemplate | None: ...

    def save(self, item: ExperimentTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentTemplate]: ...


@dataclass
class MemoryExperimentTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentTemplate]
    order: list[str]

    def find(self, code: str) -> ExperimentTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentTemplate) -> None:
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

    def list(self) -> list[ExperimentTemplate]:
        out: list[ExperimentTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_template_store() -> ExperimentTemplateStore:
    return MemoryExperimentTemplateStore(items={}, order=[])


@dataclass
class CachedExperimentTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentTemplateStore
    entries: dict[str, ExperimentTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentTemplate]:
        return self.inner.list()


def new_cached_experiment_template_store(
    inner: MemoryExperimentTemplateStore,
    ttl: int,
    clock: Clock,
) -> ExperimentTemplateStore:
    return CachedExperimentTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentTemplateQuery:
    """Selects experiment templates. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentTemplate]) -> list[ExperimentTemplate]:
        matched: list[ExperimentTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_templates(
    store: ExperimentTemplateStore,
    query: ExperimentTemplateQuery,
) -> list[ExperimentTemplate]:
    return query.apply(store.list())


class ExperimentTemplateFactor(Protocol):
    """One step of the experiment template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentTemplate, value: float) -> float: ...


@dataclass
class CapExperimentTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExperimentTemplateAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ExperimentTemplate, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class LabelExperimentTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExperimentTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExperimentTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExperimentTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExperimentTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExperimentTemplateEngine:
    """Runs the experiment template steps in order and keeps a trace of each."""

    steps: list[ExperimentTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExperimentTemplate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_experiment_template_engine(flags: Registry) -> ExperimentTemplateEngine:
    return ExperimentTemplateEngine(
        steps=[CapExperimentTemplateAdjuster(cap=36427.0), ExperimentTemplateAmountOffsetAdjuster(weight=1.55), LabelExperimentTemplateAdjuster(factors={"retail": 1.26}), RoundingExperimentTemplateAdjuster(step=5.0), FlaggedExperimentTemplateAdjuster(flags=flags, flag="experiment-template-strict", percent=-2.1), MinimumExperimentTemplateAdjuster(minimum=11.2)],
        trace=[],
        floor=1.2,
        ceiling=80938.2,
    )


@dataclass
class ExperimentTemplateView:
    """How screens and exports show a experiment template."""

    code: str
    label: str
    amount_text: str
    notes: str
    pinned_text: str
    status_label: str


def to_experiment_template_view(item: ExperimentTemplate) -> ExperimentTemplateView:
    return ExperimentTemplateView(
        code=item.code,
        label=item.label,
        amount_text=format(item.amount, ".2f"),
        notes=truncate(item.notes, 80),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_experiment_template_views(items: list[ExperimentTemplate]) -> list[ExperimentTemplateView]:
    views: list[ExperimentTemplateView] = []
    for item in items:
        views.append(to_experiment_template_view(item))
    return views


def sum_experiment_template_view(view: ExperimentTemplateView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class ExperimentTemplateReport:
    """Totals of experiment templates by label."""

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


def build_experiment_template_report(
    title: str,
    items: list[ExperimentTemplate],
    clock: Clock,
) -> ExperimentTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_experiment_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_experiment_template(score: float) -> str:
    """Names the band a experiment template score falls in."""
    if score < 22.8:
        return "elevated"
    if score < 59.8:
        return "minimal"
    if score < 63.6:
        return "watch"
    if score < 94.9:
        return "ok"
    return "low"


def summarize_batched_guardrail_requests_for_template(items: list[BatchedGuardrailRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_experiment_templates_from_request(items: list[BatchedGuardrailRequest]) -> list[ExperimentTemplate]:
    out: list[ExperimentTemplate] = []
    for item in items:
        derived = new_experiment_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_experiment_template(item: ExperimentTemplate) -> str:
    return normalize_strict_guardrail_schedule_code(item.code)
