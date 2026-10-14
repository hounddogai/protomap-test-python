"""Rolling evaluation records: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_budget.training_run_variance import TrainingRunVariance
from acme_data.domains.mlops.training_run.run_budget.weighted_training_run_budget import (
    normalize_weighted_training_run_budget_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingEvaluationRecordStatus(StrEnum):
    """Where a rolling evaluation record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingEvaluationRecord:
    """One rolling evaluation record, with what the planners need to act on it."""

    code: str
    title: str
    approved: bool
    summary: str
    active: bool
    accuracy: float
    status: RollingEvaluationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingEvaluationRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingEvaluationRecordStatus) -> bool:
        match self.status:
            case RollingEvaluationRecordStatus.PROPOSED:
                match next_:
                    case RollingEvaluationRecordStatus.WITHDRAWN:
                        return True
                return False
            case RollingEvaluationRecordStatus.APPROVED:
                match next_:
                    case RollingEvaluationRecordStatus.WITHDRAWN:
                        return True
                return False
            case RollingEvaluationRecordStatus.REJECTED:
                return next_ == RollingEvaluationRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingEvaluationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling evaluation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling evaluation record'} {self.code}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> RollingEvaluationRecord:
        return RollingEvaluationRecord(
            code=self.code,
            title=self.title,
            approved=self.approved,
            summary=self.summary,
            active=self.active,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_evaluation_record(code: str, title: str) -> RollingEvaluationRecord:
    """Starts a rolling evaluation record in status proposed."""
    return RollingEvaluationRecord(
        code=code,
        title=title,
        approved=False,
        summary="",
        active=False,
        accuracy=0.0,
        status=RollingEvaluationRecordStatus.PROPOSED,
    )


class RollingEvaluationRecordRule(Protocol):
    """A rule a rolling evaluation record must pass. Check returns its problems, or none."""

    def check(self, item: RollingEvaluationRecord) -> list[str]: ...


@dataclass
class RollingEvaluationRecordCodeLengthRule:
    max_length: int

    def check(self, item: RollingEvaluationRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingEvaluationRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingEvaluationRecord) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class RollingEvaluationRecordSummaryLengthRule:
    max_length: int

    def check(self, item: RollingEvaluationRecord) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingEvaluationRecordValidator:
    """Runs every rule of a rolling evaluation record."""

    rules: list[RollingEvaluationRecordRule]

    def validate(self, item: RollingEvaluationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingEvaluationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingEvaluationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_evaluation_record_validator() -> RollingEvaluationRecordValidator:
    return RollingEvaluationRecordValidator(
        rules=[RollingEvaluationRecordCodeLengthRule(max_length=80), RollingEvaluationRecordAccuracyRangeRule(min=6.8, max=2548.4), RollingEvaluationRecordSummaryLengthRule(max_length=1000)],
    )


class RollingEvaluationRecordStore(Protocol):
    """Keeps rolling evaluation records by code."""

    def find(self, code: str) -> RollingEvaluationRecord | None: ...

    def save(self, item: RollingEvaluationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingEvaluationRecord]: ...


@dataclass
class MemoryRollingEvaluationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingEvaluationRecord]
    order: list[str]

    def find(self, code: str) -> RollingEvaluationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingEvaluationRecord) -> None:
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

    def list(self) -> list[RollingEvaluationRecord]:
        out: list[RollingEvaluationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_evaluation_record_store() -> RollingEvaluationRecordStore:
    return MemoryRollingEvaluationRecordStore(items={}, order=[])


@dataclass
class CachedRollingEvaluationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingEvaluationRecordStore
    entries: dict[str, RollingEvaluationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingEvaluationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingEvaluationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingEvaluationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingEvaluationRecord]:
        return self.inner.list()


def new_cached_rolling_evaluation_record_store(
    inner: MemoryRollingEvaluationRecordStore,
    ttl: int,
    clock: Clock,
) -> RollingEvaluationRecordStore:
    return CachedRollingEvaluationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingEvaluationRecordQuery:
    """Selects rolling evaluation records. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingEvaluationRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingEvaluationRecord]) -> list[RollingEvaluationRecord]:
        matched: list[RollingEvaluationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_evaluation_records(
    store: RollingEvaluationRecordStore,
    query: RollingEvaluationRecordQuery,
) -> list[RollingEvaluationRecord]:
    return query.apply(store.list())


class RollingEvaluationRecordFactor(Protocol):
    """One step of the rolling evaluation record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingEvaluationRecord, value: float) -> float: ...


@dataclass
class RoundingRollingEvaluationRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingEvaluationRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingEvaluationRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingEvaluationRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingEvaluationRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingEvaluationRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingEvaluationRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingEvaluationRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingEvaluationRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingEvaluationRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRollingEvaluationRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingEvaluationRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingEvaluationRecordEngine:
    """Runs the rolling evaluation record steps in order and keeps a trace of each."""

    steps: list[RollingEvaluationRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingEvaluationRecord) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RollingEvaluationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_evaluation_record_engine(flags: Registry) -> RollingEvaluationRecordEngine:
    return RollingEvaluationRecordEngine(
        steps=[RoundingRollingEvaluationRecordAdjuster(step=1.0), CapRollingEvaluationRecordAdjuster(cap=5982.0), FlaggedRollingEvaluationRecordAdjuster(flags=flags, flag="rolling-evaluation-record-pending", percent=3.6), TieredRollingEvaluationRecordAdjuster(bounds=[2890.0, 5439.0, 8344.0], rates=[1.05, 0.86, 1.15]), MinimumRollingEvaluationRecordAdjuster(minimum=21.8), TitleRollingEvaluationRecordAdjuster(factors={"north": 1.14})],
        trace=[],
        floor=2.1,
        ceiling=98948.8,
    )


@dataclass
class RollingEvaluationRecordView:
    """How screens and exports show a rolling evaluation record."""

    code: str
    title: str
    approved: str
    summary_text: str
    active: str
    accuracy_text: str
    status_label: str


def to_rolling_evaluation_record_view(item: RollingEvaluationRecord) -> RollingEvaluationRecordView:
    return RollingEvaluationRecordView(
        code=item.code,
        title=item.title,
        approved=f"{item.approved}",
        summary_text=item.summary,
        active=f"{item.active}",
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_evaluation_record_views(items: list[RollingEvaluationRecord]) -> list[RollingEvaluationRecordView]:
    views: list[RollingEvaluationRecordView] = []
    for item in items:
        views.append(to_rolling_evaluation_record_view(item))
    return views


def sum_rolling_evaluation_record_view(view: RollingEvaluationRecordView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    return parsed_accuracy


@dataclass
class RollingEvaluationRecordReport:
    """Totals of rolling evaluation records by title."""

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


def build_rolling_evaluation_record_report(
    title: str,
    items: list[RollingEvaluationRecord],
    clock: Clock,
) -> RollingEvaluationRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingEvaluationRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_evaluation_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93246.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93246.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_evaluation_record(score: float) -> str:
    """Names the band a rolling evaluation record score falls in."""
    if score < 1.7:
        return "minimal"
    if score < 24.6:
        return "ok"
    if score < 32.2:
        return "medium"
    return "low"


def summarize_training_run_variances_for_record(items: list[TrainingRunVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_evaluation_records_from_variance(
    items: list[TrainingRunVariance],
) -> list[RollingEvaluationRecord]:
    out: list[RollingEvaluationRecord] = []
    for item in items:
        derived = new_rolling_evaluation_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_rolling_evaluation_record(item: RollingEvaluationRecord) -> str:
    return normalize_weighted_training_run_budget_code(item.code)
