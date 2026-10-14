"""Analysis baselines: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.plan.experiment_plan import ExperimentPlan
from acme_data.domains.experimentation.experiment.plan.global_experiment_summary import (
    normalize_global_experiment_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisBaselineStatus(StrEnum):
    """Where a analysis baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AnalysisBaseline:
    """The record of a analysis baseline and its current status."""

    code: str
    name: str
    minimum: float
    attributes: dict[str, str]
    retries: int
    ratio: float
    capacity: int
    quantity: int
    visible: bool
    status: AnalysisBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AnalysisBaselineStatus) -> bool:
        match self.status:
            case AnalysisBaselineStatus.PLANNED:
                match next_:
                    case AnalysisBaselineStatus.COMPLETED:
                        return True
                return False
            case AnalysisBaselineStatus.SCHEDULED:
                match next_:
                    case AnalysisBaselineStatus.IN_PROGRESS | AnalysisBaselineStatus.COMPLETED:
                        return True
                return False
            case AnalysisBaselineStatus.IN_PROGRESS:
                return next_ == AnalysisBaselineStatus.CANCELLED
            case AnalysisBaselineStatus.COMPLETED:
                return next_ == AnalysisBaselineStatus.CANCELLED
        return False

    def move_to(self, next_: AnalysisBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'analysis baseline'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.capacity) - float(self.quantity), 2)

    def copy(self) -> AnalysisBaseline:
        return AnalysisBaseline(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            attributes=self.attributes,
            retries=self.retries,
            ratio=self.ratio,
            capacity=self.capacity,
            quantity=self.quantity,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_baseline(code: str, name: str) -> AnalysisBaseline:
    """Starts a analysis baseline in status planned."""
    return AnalysisBaseline(
        code=code,
        name=name,
        minimum=0.0,
        attributes={},
        retries=0,
        ratio=0.0,
        capacity=0,
        quantity=0,
        visible=False,
        status=AnalysisBaselineStatus.PLANNED,
    )


class AnalysisBaselineRule(Protocol):
    """A rule a analysis baseline must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisBaseline) -> list[str]: ...


@dataclass
class AnalysisBaselineCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisBaselineRequiredNameRule:
    message: str

    def check(self, item: AnalysisBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisBaselineRatioRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisBaseline) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisBaselineValidator:
    """Runs every rule of a analysis baseline."""

    rules: list[AnalysisBaselineRule]

    def validate(self, item: AnalysisBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_baseline_validator() -> AnalysisBaselineValidator:
    return AnalysisBaselineValidator(
        rules=[AnalysisBaselineCodeLengthRule(max_length=120), AnalysisBaselineRequiredNameRule(message="analysis baseline needs an entry"), AnalysisBaselineRatioRangeRule(min=7.0, max=4772.6)],
    )


class AnalysisBaselineStore(Protocol):
    """Keeps analysis baselines by code."""

    def find(self, code: str) -> AnalysisBaseline | None: ...

    def save(self, item: AnalysisBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisBaseline]: ...


@dataclass
class MemoryAnalysisBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisBaseline]
    order: list[str]

    def find(self, code: str) -> AnalysisBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisBaseline) -> None:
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

    def list(self) -> list[AnalysisBaseline]:
        out: list[AnalysisBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_baseline_store() -> AnalysisBaselineStore:
    return MemoryAnalysisBaselineStore(items={}, order=[])


@dataclass
class CachedAnalysisBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisBaselineStore
    entries: dict[str, AnalysisBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisBaseline]:
        return self.inner.list()


def new_cached_analysis_baseline_store(
    inner: MemoryAnalysisBaselineStore,
    ttl: int,
    clock: Clock,
) -> AnalysisBaselineStore:
    return CachedAnalysisBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisBaselineQuery:
    """Selects analysis baselines. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisBaseline]) -> list[AnalysisBaseline]:
        matched: list[AnalysisBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_baselines(store: AnalysisBaselineStore, query: AnalysisBaselineQuery) -> list[AnalysisBaseline]:
    return query.apply(store.list())


class AnalysisBaselineModifier(Protocol):
    """One step of the analysis baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisBaseline, value: float) -> float: ...


@dataclass
class CapAnalysisBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameAnalysisBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AnalysisBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAnalysisBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAnalysisBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAnalysisBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AnalysisBaselineEngine:
    """Runs the analysis baseline steps in order and keeps a trace of each."""

    steps: list[AnalysisBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AnalysisBaseline) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[AnalysisBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_analysis_baseline_engine(flags: Registry) -> AnalysisBaselineEngine:
    return AnalysisBaselineEngine(
        steps=[CapAnalysisBaselineAdjuster(cap=11552.0), NameAnalysisBaselineAdjuster(factors={"retail": 1.0}), PercentAnalysisBaselineAdjuster(percent=2.3), TieredAnalysisBaselineAdjuster(bounds=[4245.0, 9643.0], rates=[0.95, 1.07]), FlaggedAnalysisBaselineAdjuster(flags=flags, flag="analysis-baseline-batched", percent=-4.0), MinimumAnalysisBaselineAdjuster(minimum=12.6)],
        trace=[],
        floor=1.7,
        ceiling=44180.0,
    )


@dataclass
class AnalysisBaselineView:
    """How screens and exports show a analysis baseline."""

    code_text: str
    name: str
    minimum_text: str
    retries_text: str
    ratio: str
    capacity: str
    quantity: str
    visible_text: str
    status_label: str


def to_analysis_baseline_view(item: AnalysisBaseline) -> AnalysisBaselineView:
    return AnalysisBaselineView(
        code_text=truncate(item.code, 80),
        name=item.name,
        minimum_text=format(item.minimum, ".2f"),
        retries_text=str(item.retries),
        ratio=format(item.ratio, ".2f"),
        capacity=str(item.capacity),
        quantity=str(item.quantity),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_analysis_baseline_views(items: list[AnalysisBaseline]) -> list[AnalysisBaselineView]:
    views: list[AnalysisBaselineView] = []
    for item in items:
        views.append(to_analysis_baseline_view(item))
    return views


def sum_analysis_baseline_view(view: AnalysisBaselineView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_retries = int(view.retries_text)
    parsed_ratio = float(view.ratio)
    return parsed_minimum + float(parsed_retries) + parsed_ratio


@dataclass
class AnalysisBaselineReport:
    """Totals of analysis baselines by name."""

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


def build_analysis_baseline_report(
    title: str,
    items: list[AnalysisBaseline],
    clock: Clock,
) -> AnalysisBaselineReport:
    groups: dict[str, list[AnalysisBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return AnalysisBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisBaselineCoordinator:
    """Moves analysis baselines through their life cycle and keeps a journal of what it did."""

    store: AnalysisBaselineStore
    validator: AnalysisBaselineValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisBaselineStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisBaselineStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis baseline {code} not found")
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


def new_analysis_baseline_coordinator(
    store: AnalysisBaselineStore,
    clock: Clock,
    flags: Registry,
) -> AnalysisBaselineCoordinator:
    return AnalysisBaselineCoordinator(
        store=store,
        validator=default_analysis_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_baseline_engine(flags),
    )


def analysis_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_analysis_baseline(score: float) -> str:
    """Names the band a analysis baseline score falls in."""
    if score < 30.6:
        return "ok"
    if score < 78.0:
        return "elevated"
    if score < 90.5:
        return "high"
    return "watch"


def summarize_experiment_plans_for_baseline(items: list[ExperimentPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_analysis_baselines_from_plan(items: list[ExperimentPlan]) -> list[AnalysisBaseline]:
    out: list[AnalysisBaseline] = []
    for item in items:
        derived = new_analysis_baseline(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_analysis_baseline(item: AnalysisBaseline) -> str:
    return normalize_global_experiment_summary_code(item.code)
