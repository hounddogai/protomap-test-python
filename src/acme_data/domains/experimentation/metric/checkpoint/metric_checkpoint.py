"""Metric checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.checkpoint.lenient_analysis_draft import LenientAnalysisDraft
from acme_data.domains.experimentation.analysis.checkpoint.seasonal_analysis_checkpoint import (
    classify_seasonal_analysis_checkpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricCheckpointStatus(StrEnum):
    """Where a metric checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MetricCheckpoint:
    """The record of a metric checkpoint and its current status."""

    code: str
    title: str
    sample_rate: float
    window_days: int
    description: str
    budget: float
    attributes: dict[str, str]
    status: MetricCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MetricCheckpointStatus) -> bool:
        match self.status:
            case MetricCheckpointStatus.DRAFT:
                return next_ == MetricCheckpointStatus.SUSPENDED
            case MetricCheckpointStatus.PENDING:
                return next_ == MetricCheckpointStatus.CLOSED
            case MetricCheckpointStatus.ACTIVE:
                return next_ == MetricCheckpointStatus.CLOSED
            case MetricCheckpointStatus.SUSPENDED:
                match next_:
                    case MetricCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'metric checkpoint'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.window_days) - self.budget, 2)

    def copy(self) -> MetricCheckpoint:
        return MetricCheckpoint(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            description=self.description,
            budget=self.budget,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_checkpoint(code: str, title: str) -> MetricCheckpoint:
    """Starts a metric checkpoint in status draft."""
    return MetricCheckpoint(
        code=code,
        title=title,
        sample_rate=0.0,
        window_days=0,
        description="",
        budget=0.0,
        attributes={},
        status=MetricCheckpointStatus.DRAFT,
    )


class MetricCheckpointRule(Protocol):
    """A rule a metric checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: MetricCheckpoint) -> list[str]: ...


@dataclass
class MetricCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: MetricCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricCheckpointRequiredDescriptionRule:
    message: str

    def check(self, item: MetricCheckpoint) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricCheckpointWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: MetricCheckpoint) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class MetricCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: MetricCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricCheckpointDescriptionLengthRule:
    max_length: int

    def check(self, item: MetricCheckpoint) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricCheckpointRequiredCodeRule:
    message: str

    def check(self, item: MetricCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricCheckpointValidator:
    """Runs every rule of a metric checkpoint."""

    rules: list[MetricCheckpointRule]

    def validate(self, item: MetricCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_checkpoint_validator() -> MetricCheckpointValidator:
    return MetricCheckpointValidator(
        rules=[MetricCheckpointCodeLengthRule(max_length=86400), MetricCheckpointRequiredDescriptionRule(message="metric checkpoint needs a value"), MetricCheckpointWindowDaysRangeRule(min=255, max=1000), MetricCheckpointCodePrefixRule(prefix="REF"), MetricCheckpointDescriptionLengthRule(max_length=3600), MetricCheckpointRequiredCodeRule(message="metric checkpoint needs an entry")],
    )


class MetricCheckpointStore(Protocol):
    """Keeps metric checkpoints by code."""

    def find(self, code: str) -> MetricCheckpoint | None: ...

    def save(self, item: MetricCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricCheckpoint]: ...


@dataclass
class MemoryMetricCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricCheckpoint]
    order: list[str]

    def find(self, code: str) -> MetricCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricCheckpoint) -> None:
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

    def list(self) -> list[MetricCheckpoint]:
        out: list[MetricCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_checkpoint_store() -> MetricCheckpointStore:
    return MemoryMetricCheckpointStore(items={}, order=[])


@dataclass
class CachedMetricCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricCheckpointStore
    entries: dict[str, MetricCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricCheckpoint]:
        return self.inner.list()


def new_cached_metric_checkpoint_store(
    inner: MemoryMetricCheckpointStore,
    ttl: int,
    clock: Clock,
) -> MetricCheckpointStore:
    return CachedMetricCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricCheckpointQuery:
    """Selects metric checkpoints. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricCheckpoint]) -> list[MetricCheckpoint]:
        matched: list[MetricCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_checkpoints(store: MetricCheckpointStore, query: MetricCheckpointQuery) -> list[MetricCheckpoint]:
    return query.apply(store.list())


class MetricCheckpointAdjuster(Protocol):
    """One step of the metric checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricCheckpoint, value: float) -> float: ...


@dataclass
class MetricCheckpointBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: MetricCheckpoint, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class FlaggedMetricCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMetricCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleMetricCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MetricCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricCheckpointEngine:
    """Runs the metric checkpoint steps in order and keeps a trace of each."""

    steps: list[MetricCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MetricCheckpoint) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_metric_checkpoint_engine(flags: Registry) -> MetricCheckpointEngine:
    return MetricCheckpointEngine(
        steps=[MetricCheckpointBudgetOffsetAdjuster(weight=0.96), FlaggedMetricCheckpointAdjuster(flags=flags, flag="metric-checkpoint-manual", percent=4.2), RoundingMetricCheckpointAdjuster(step=0.1), TitleMetricCheckpointAdjuster(factors={"central": 0.98})],
        trace=[],
        floor=4.1,
        ceiling=46917.7,
    )


@dataclass
class MetricCheckpointView:
    """How screens and exports show a metric checkpoint."""

    code: str
    title: str
    sample_rate: str
    window_days_text: str
    description_text: str
    budget: str
    status_label: str


def to_metric_checkpoint_view(item: MetricCheckpoint) -> MetricCheckpointView:
    return MetricCheckpointView(
        code=item.code,
        title=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        window_days_text=str(item.window_days),
        description_text=truncate(item.description, 80),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_checkpoint_views(items: list[MetricCheckpoint]) -> list[MetricCheckpointView]:
    views: list[MetricCheckpointView] = []
    for item in items:
        views.append(to_metric_checkpoint_view(item))
    return views


def sum_metric_checkpoint_view(view: MetricCheckpointView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_window_days = int(view.window_days_text)
    parsed_budget = float(view.budget)
    return parsed_sample_rate + float(parsed_window_days) + parsed_budget


@dataclass
class MetricCheckpointReport:
    """Totals of metric checkpoints by title."""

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


def build_metric_checkpoint_report(
    title: str,
    items: list[MetricCheckpoint],
    clock: Clock,
) -> MetricCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return MetricCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MetricCheckpointWorkflow:
    """Moves metric checkpoints through their life cycle and keeps a journal of what it did."""

    store: MetricCheckpointStore
    validator: MetricCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: MetricCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric checkpoint {code} not found")
        result = self.engine.price(item)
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


def new_metric_checkpoint_workflow(
    store: MetricCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> MetricCheckpointWorkflow:
    return MetricCheckpointWorkflow(
        store=store,
        validator=default_metric_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_checkpoint_engine(flags),
    )


def metric_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_metric_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_metric_checkpoint_code(code: str) -> str:
    """Puts a metric checkpoint code in its canonical MC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MC-"):
        return clean
    return f"MC-{clean.replace(' ', '-')}"


def summarize_lenient_analysis_drafts_for_checkpoint(items: list[LenientAnalysisDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_metric_checkpoints_from_draft(items: list[LenientAnalysisDraft]) -> list[MetricCheckpoint]:
    out: list[MetricCheckpoint] = []
    for item in items:
        derived = new_metric_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_metric_checkpoint(item: MetricCheckpoint) -> str:
    return classify_seasonal_analysis_checkpoint(item.weighted_total())
