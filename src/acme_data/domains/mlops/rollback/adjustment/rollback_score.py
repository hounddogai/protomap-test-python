"""Rollback scores: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.batch.default_training_run_batch import DefaultTrainingRunBatch
from acme_data.domains.mlops.training_run.batch.training_run_manifest import training_run_manifest_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackScoreStatus(StrEnum):
    """Where a rollback score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollbackScore:
    """A rollback score. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    currency: str
    row_count: int
    duration_minutes: int
    partition: str
    attempts: int
    amount: float
    status: RollbackScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollbackScoreStatus) -> bool:
        match self.status:
            case RollbackScoreStatus.PLANNED:
                return next_ == RollbackScoreStatus.COMPLETED or next_ == RollbackScoreStatus.CANCELLED
            case RollbackScoreStatus.SCHEDULED:
                return next_ == RollbackScoreStatus.COMPLETED
            case RollbackScoreStatus.IN_PROGRESS:
                return next_ == RollbackScoreStatus.COMPLETED
            case RollbackScoreStatus.COMPLETED:
                return next_ == RollbackScoreStatus.CANCELLED
        return False

    def move_to(self, next_: RollbackScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.row_count) + float(self.duration_minutes), 2)

    def copy(self) -> RollbackScore:
        return RollbackScore(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            currency=self.currency,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            attempts=self.attempts,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rollback_score(code: str, title: str) -> RollbackScore:
    """Starts a rollback score in status planned."""
    return RollbackScore(
        code=code,
        title=title,
        threshold=0.0,
        currency="",
        row_count=0,
        duration_minutes=0,
        partition="",
        attempts=0,
        amount=0.0,
        status=RollbackScoreStatus.PLANNED,
    )


class RollbackScoreRule(Protocol):
    """A rule a rollback score must pass. Check returns its problems, or none."""

    def check(self, item: RollbackScore) -> list[str]: ...


@dataclass
class RollbackScoreRequiredPartitionRule:
    message: str

    def check(self, item: RollbackScore) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackScoreCodeLengthRule:
    max_length: int

    def check(self, item: RollbackScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackScoreCodePrefixRule:
    prefix: str

    def check(self, item: RollbackScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackScoreAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollbackScore) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackScoreCurrencyLengthRule:
    max_length: int

    def check(self, item: RollbackScore) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackScoreRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RollbackScore) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RollbackScoreValidator:
    """Runs every rule of a rollback score."""

    rules: list[RollbackScoreRule]

    def validate(self, item: RollbackScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_score_validator() -> RollbackScoreValidator:
    return RollbackScoreValidator(
        rules=[RollbackScoreRequiredPartitionRule(message="rollback score needs a value"), RollbackScoreCodeLengthRule(max_length=64), RollbackScoreCodePrefixRule(prefix="REF"), RollbackScoreAttemptsRangeRule(min=64, max=255), RollbackScoreCurrencyLengthRule(max_length=64), RollbackScoreRowCountRangeRule(min=64, max=64)],
    )


class RollbackScoreStore(Protocol):
    """Keeps rollback scores by code."""

    def find(self, code: str) -> RollbackScore | None: ...

    def save(self, item: RollbackScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackScore]: ...


@dataclass
class MemoryRollbackScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackScore]
    order: list[str]

    def find(self, code: str) -> RollbackScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackScore) -> None:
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

    def list(self) -> list[RollbackScore]:
        out: list[RollbackScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_score_store() -> RollbackScoreStore:
    return MemoryRollbackScoreStore(items={}, order=[])


@dataclass
class CachedRollbackScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackScoreStore
    entries: dict[str, RollbackScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackScore]:
        return self.inner.list()


def new_cached_rollback_score_store(inner: MemoryRollbackScoreStore, ttl: int, clock: Clock) -> RollbackScoreStore:
    return CachedRollbackScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackScoreQuery:
    """Selects rollback scores. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackScore]) -> list[RollbackScore]:
        matched: list[RollbackScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_scores(store: RollbackScoreStore, query: RollbackScoreQuery) -> list[RollbackScore]:
    return query.apply(store.list())


class RollbackScoreStep(Protocol):
    """One step of the rollback score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackScore, value: float) -> float: ...


@dataclass
class PercentRollbackScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleRollbackScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollbackScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollbackScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollbackScoreEngine:
    """Runs the rollback score steps in order and keeps a trace of each."""

    steps: list[RollbackScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackScore) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[RollbackScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_score_engine() -> RollbackScoreEngine:
    return RollbackScoreEngine(
        steps=[PercentRollbackScoreAdjuster(percent=6.2), TitleRollbackScoreAdjuster(factors={"central": 0.93, "south": 1.23}), MinimumRollbackScoreAdjuster(minimum=11.3)],
        trace=[],
        floor=2.8,
        ceiling=20868.9,
    )


@dataclass
class RollbackScoreView:
    """How screens and exports show a rollback score."""

    code: str
    title: str
    threshold: str
    currency_text: str
    row_count: str
    duration_minutes: str
    partition_text: str
    attempts: str
    amount: str
    status_label: str


def to_rollback_score_view(item: RollbackScore) -> RollbackScoreView:
    return RollbackScoreView(
        code=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        currency_text=truncate(item.currency, 64),
        row_count=str(item.row_count),
        duration_minutes=str(item.duration_minutes),
        partition_text=truncate(item.partition, 120),
        attempts=str(item.attempts),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_score_views(items: list[RollbackScore]) -> list[RollbackScoreView]:
    views: list[RollbackScoreView] = []
    for item in items:
        views.append(to_rollback_score_view(item))
    return views


def sum_rollback_score_view(view: RollbackScoreView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_row_count = int(view.row_count)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_threshold + float(parsed_row_count) + float(parsed_duration_minutes)


@dataclass
class RollbackScoreReport:
    """Totals of rollback scores by title."""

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


def build_rollback_score_report(title: str, items: list[RollbackScore], clock: Clock) -> RollbackScoreReport:
    groups: dict[str, list[RollbackScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollbackScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return RollbackScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def rollback_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_default_training_run_batches_for_score(items: list[DefaultTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rollback_scores_from_batch(items: list[DefaultTrainingRunBatch]) -> list[RollbackScore]:
    out: list[RollbackScore] = []
    for item in items:
        derived = new_rollback_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_rollback_score(item: RollbackScore) -> float:
    return training_run_manifest_weight(6, True)
