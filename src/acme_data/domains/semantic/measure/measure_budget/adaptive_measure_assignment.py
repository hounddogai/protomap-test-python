"""Adaptive measure assignments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.override_item.query_plan_override import (
    QueryPlanOverride,
    query_plan_override_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveMeasureAssignmentStatus(StrEnum):
    """Where a adaptive measure assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveMeasureAssignment:
    """The record of a adaptive measure assignment and its current status."""

    code: str
    name: str
    bytes_scanned: int
    reviewer: str
    attributes: dict[str, str]
    sequence: int
    feature_name: str
    row_count: int
    cost: float
    source: str
    budget: float
    status: AdaptiveMeasureAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMeasureAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMeasureAssignmentStatus) -> bool:
        match self.status:
            case AdaptiveMeasureAssignmentStatus.NEW:
                match next_:
                    case AdaptiveMeasureAssignmentStatus.QUEUED | AdaptiveMeasureAssignmentStatus.FAILED:
                        return True
                return False
            case AdaptiveMeasureAssignmentStatus.QUEUED:
                return next_ == AdaptiveMeasureAssignmentStatus.DONE or next_ == AdaptiveMeasureAssignmentStatus.FAILED
            case AdaptiveMeasureAssignmentStatus.RUNNING:
                match next_:
                    case AdaptiveMeasureAssignmentStatus.DONE | AdaptiveMeasureAssignmentStatus.FAILED:
                        return True
                return False
            case AdaptiveMeasureAssignmentStatus.DONE:
                return next_ == AdaptiveMeasureAssignmentStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveMeasureAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive measure assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive measure assignment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.sequence) + float(self.row_count), 2)

    def copy(self) -> AdaptiveMeasureAssignment:
        return AdaptiveMeasureAssignment(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            reviewer=self.reviewer,
            attributes=self.attributes,
            sequence=self.sequence,
            feature_name=self.feature_name,
            row_count=self.row_count,
            cost=self.cost,
            source=self.source,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_measure_assignment(code: str, name: str) -> AdaptiveMeasureAssignment:
    """Starts a adaptive measure assignment in status new."""
    return AdaptiveMeasureAssignment(
        code=code,
        name=name,
        bytes_scanned=0,
        reviewer="",
        attributes={},
        sequence=0,
        feature_name="",
        row_count=0,
        cost=0.0,
        source="",
        budget=0.0,
        status=AdaptiveMeasureAssignmentStatus.NEW,
    )


class AdaptiveMeasureAssignmentRule(Protocol):
    """A rule a adaptive measure assignment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMeasureAssignment) -> list[str]: ...


@dataclass
class AdaptiveMeasureAssignmentRequiredReviewerRule:
    message: str

    def check(self, item: AdaptiveMeasureAssignment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMeasureAssignmentAllowedSourceRule:
    allowed: list[str]

    def check(self, item: AdaptiveMeasureAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is stale"]
        return []


@dataclass
class AdaptiveMeasureAssignmentCostRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveMeasureAssignment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveMeasureAssignmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveMeasureAssignment) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveMeasureAssignmentNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveMeasureAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMeasureAssignmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveMeasureAssignment) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveMeasureAssignmentValidator:
    """Runs every rule of a adaptive measure assignment."""

    rules: list[AdaptiveMeasureAssignmentRule]

    def validate(self, item: AdaptiveMeasureAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveMeasureAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMeasureAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_measure_assignment_validator() -> AdaptiveMeasureAssignmentValidator:
    return AdaptiveMeasureAssignmentValidator(
        rules=[AdaptiveMeasureAssignmentRequiredReviewerRule(message="adaptive measure assignment needs an entry"), AdaptiveMeasureAssignmentAllowedSourceRule(allowed=["tiered", "legacy", "capped"]), AdaptiveMeasureAssignmentCostRangeRule(min=5.3, max=1655.9), AdaptiveMeasureAssignmentBytesScannedRangeRule(min=16, max=32), AdaptiveMeasureAssignmentNameLengthRule(max_length=255), AdaptiveMeasureAssignmentRowCountRangeRule(min=120, max=86400)],
    )


class AdaptiveMeasureAssignmentStore(Protocol):
    """Keeps adaptive measure assignments by code."""

    def find(self, code: str) -> AdaptiveMeasureAssignment | None: ...

    def save(self, item: AdaptiveMeasureAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMeasureAssignment]: ...


@dataclass
class MemoryAdaptiveMeasureAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMeasureAssignment]
    order: list[str]

    def find(self, code: str) -> AdaptiveMeasureAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMeasureAssignment) -> None:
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

    def list(self) -> list[AdaptiveMeasureAssignment]:
        out: list[AdaptiveMeasureAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_measure_assignment_store() -> AdaptiveMeasureAssignmentStore:
    return MemoryAdaptiveMeasureAssignmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveMeasureAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMeasureAssignmentStore
    entries: dict[str, AdaptiveMeasureAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMeasureAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMeasureAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMeasureAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMeasureAssignment]:
        return self.inner.list()


def new_cached_adaptive_measure_assignment_store(
    inner: MemoryAdaptiveMeasureAssignmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMeasureAssignmentStore:
    return CachedAdaptiveMeasureAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMeasureAssignmentQuery:
    """Selects adaptive measure assignments. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMeasureAssignment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMeasureAssignment]) -> list[AdaptiveMeasureAssignment]:
        matched: list[AdaptiveMeasureAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_measure_assignments(
    store: AdaptiveMeasureAssignmentStore,
    query: AdaptiveMeasureAssignmentQuery,
) -> list[AdaptiveMeasureAssignment]:
    return query.apply(store.list())


class AdaptiveMeasureAssignmentFactor(Protocol):
    """One step of the adaptive measure assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMeasureAssignment, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveMeasureAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveMeasureAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveMeasureAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveMeasureAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveMeasureAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveMeasureAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceAdaptiveMeasureAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AdaptiveMeasureAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveMeasureAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveMeasureAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveMeasureAssignmentEngine:
    """Runs the adaptive measure assignment steps in order and keeps a trace of each."""

    steps: list[AdaptiveMeasureAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveMeasureAssignment) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveMeasureAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_measure_assignment_engine(flags: Registry) -> AdaptiveMeasureAssignmentEngine:
    return AdaptiveMeasureAssignmentEngine(
        steps=[FlaggedAdaptiveMeasureAssignmentAdjuster(flags=flags, flag="adaptive-measure-assignment-regional", percent=4.7), MinimumAdaptiveMeasureAssignmentAdjuster(minimum=25.1), PercentAdaptiveMeasureAssignmentAdjuster(percent=-5.0), SourceAdaptiveMeasureAssignmentAdjuster(factors={"retail": 0.98}), CapAdaptiveMeasureAssignmentAdjuster(cap=16033.0)],
        trace=[],
        floor=1.9,
        ceiling=75278.5,
    )


@dataclass
class AdaptiveMeasureAssignmentView:
    """How screens and exports show a adaptive measure assignment."""

    code: str
    name: str
    bytes_scanned: str
    reviewer: str
    sequence: str
    feature_name: str
    row_count: str
    cost_text: str
    source: str
    budget: str
    status_label: str


def to_adaptive_measure_assignment_view(item: AdaptiveMeasureAssignment) -> AdaptiveMeasureAssignmentView:
    return AdaptiveMeasureAssignmentView(
        code=item.code,
        name=item.name,
        bytes_scanned=str(item.bytes_scanned),
        reviewer=truncate(item.reviewer, 40),
        sequence=str(item.sequence),
        feature_name=item.feature_name,
        row_count=str(item.row_count),
        cost_text=format(item.cost, ".2f"),
        source=truncate(item.source, 64),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_measure_assignment_views(
    items: list[AdaptiveMeasureAssignment],
) -> list[AdaptiveMeasureAssignmentView]:
    views: list[AdaptiveMeasureAssignmentView] = []
    for item in items:
        views.append(to_adaptive_measure_assignment_view(item))
    return views


def sum_adaptive_measure_assignment_view(view: AdaptiveMeasureAssignmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sequence = int(view.sequence)
    parsed_row_count = int(view.row_count)
    return float(parsed_bytes_scanned) + float(parsed_sequence) + float(parsed_row_count)


@dataclass
class AdaptiveMeasureAssignmentReport:
    """Totals of adaptive measure assignments by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_adaptive_measure_assignment_report(
    title: str,
    items: list[AdaptiveMeasureAssignment],
    clock: Clock,
) -> AdaptiveMeasureAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveMeasureAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveMeasureAssignmentWorkflow:
    """Moves adaptive measure assignments through their life cycle and keeps a journal of what it did."""

    store: AdaptiveMeasureAssignmentStore
    validator: AdaptiveMeasureAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveMeasureAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveMeasureAssignmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveMeasureAssignmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure assignment {code} not found")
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


def new_adaptive_measure_assignment_workflow(
    store: AdaptiveMeasureAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveMeasureAssignmentWorkflow:
    return AdaptiveMeasureAssignmentWorkflow(
        store=store,
        validator=default_adaptive_measure_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_measure_assignment_engine(flags),
    )


def adaptive_measure_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_adaptive_measure_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-measure-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_adaptive_measure_assignment(score: float) -> str:
    """Names the band a adaptive measure assignment score falls in."""
    if score < 14.8:
        return "minimal"
    if score < 46.5:
        return "watch"
    if score < 82.7:
        return "high"
    if score < 83.4:
        return "ok"
    return "low"


def normalize_adaptive_measure_assignment_code(code: str) -> str:
    """Puts a adaptive measure assignment code in its canonical AMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AMA-"):
        return clean
    return f"AMA-{clean.replace(' ', '-')}"


def summarize_query_plan_overrides_for_assignment(items: list[QueryPlanOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_adaptive_measure_assignments_from_override(
    items: list[QueryPlanOverride],
) -> list[AdaptiveMeasureAssignment]:
    out: list[AdaptiveMeasureAssignment] = []
    for item in items:
        derived = new_adaptive_measure_assignment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_adaptive_measure_assignment(item: AdaptiveMeasureAssignment) -> str:
    return query_plan_override_bucket(item.projected_value())
