"""Batched experiment baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedExperimentBaselineStatus(StrEnum):
    """Where a batched experiment baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedExperimentBaseline:
    """A batched experiment baseline. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    retries: int
    sample_rate: float
    reviewer: str
    summary: str
    partition: str
    threshold: float
    status: BatchedExperimentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExperimentBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedExperimentBaselineStatus) -> bool:
        match self.status:
            case BatchedExperimentBaselineStatus.CREATED:
                return next_ == BatchedExperimentBaselineStatus.PUBLISHED or next_ == BatchedExperimentBaselineStatus.RETIRED
            case BatchedExperimentBaselineStatus.VALIDATED:
                match next_:
                    case BatchedExperimentBaselineStatus.PUBLISHED | BatchedExperimentBaselineStatus.RETIRED:
                        return True
                return False
            case BatchedExperimentBaselineStatus.PUBLISHED:
                return next_ == BatchedExperimentBaselineStatus.RETIRED
        return False

    def move_to(self, next_: BatchedExperimentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched experiment baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched experiment baseline'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.retries) - self.threshold, 2)

    def copy(self) -> BatchedExperimentBaseline:
        return BatchedExperimentBaseline(
            code=self.code,
            title=self.title,
            approved=self.approved,
            retries=self.retries,
            sample_rate=self.sample_rate,
            reviewer=self.reviewer,
            summary=self.summary,
            partition=self.partition,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_experiment_baseline(code: str, title: str) -> BatchedExperimentBaseline:
    """Starts a batched experiment baseline in status created."""
    return BatchedExperimentBaseline(
        code=code,
        title=title,
        approved=False,
        retries=0,
        sample_rate=0.0,
        reviewer="",
        summary="",
        partition="",
        threshold=0.0,
        status=BatchedExperimentBaselineStatus.CREATED,
    )


class BatchedExperimentBaselineRule(Protocol):
    """A rule a batched experiment baseline must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExperimentBaseline) -> list[str]: ...


@dataclass
class BatchedExperimentBaselineSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExperimentBaseline) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class BatchedExperimentBaselineCodeLengthRule:
    max_length: int

    def check(self, item: BatchedExperimentBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExperimentBaselineThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExperimentBaseline) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class BatchedExperimentBaselineValidator:
    """Runs every rule of a batched experiment baseline."""

    rules: list[BatchedExperimentBaselineRule]

    def validate(self, item: BatchedExperimentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedExperimentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExperimentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_experiment_baseline_validator() -> BatchedExperimentBaselineValidator:
    return BatchedExperimentBaselineValidator(
        rules=[BatchedExperimentBaselineSampleRateRangeRule(min=9.5, max=2810.3), BatchedExperimentBaselineCodeLengthRule(max_length=32), BatchedExperimentBaselineThresholdRangeRule(min=3.3, max=2389.6)],
    )


class BatchedExperimentBaselineStore(Protocol):
    """Keeps batched experiment baselines by code."""

    def find(self, code: str) -> BatchedExperimentBaseline | None: ...

    def save(self, item: BatchedExperimentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExperimentBaseline]: ...


@dataclass
class MemoryBatchedExperimentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExperimentBaseline]
    order: list[str]

    def find(self, code: str) -> BatchedExperimentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExperimentBaseline) -> None:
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

    def list(self) -> list[BatchedExperimentBaseline]:
        out: list[BatchedExperimentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_experiment_baseline_store() -> BatchedExperimentBaselineStore:
    return MemoryBatchedExperimentBaselineStore(items={}, order=[])


@dataclass
class CachedBatchedExperimentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExperimentBaselineStore
    entries: dict[str, BatchedExperimentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExperimentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExperimentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExperimentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExperimentBaseline]:
        return self.inner.list()


def new_cached_batched_experiment_baseline_store(
    inner: MemoryBatchedExperimentBaselineStore,
    ttl: int,
    clock: Clock,
) -> BatchedExperimentBaselineStore:
    return CachedBatchedExperimentBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExperimentBaselineQuery:
    """Selects batched experiment baselines. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExperimentBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExperimentBaseline]) -> list[BatchedExperimentBaseline]:
        matched: list[BatchedExperimentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_experiment_baselines(
    store: BatchedExperimentBaselineStore,
    query: BatchedExperimentBaselineQuery,
) -> list[BatchedExperimentBaseline]:
    return query.apply(store.list())


class BatchedExperimentBaselineStep(Protocol):
    """One step of the batched experiment baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExperimentBaseline, value: float) -> float: ...


@dataclass
class PercentBatchedExperimentBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExperimentBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedExperimentBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedExperimentBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedExperimentBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExperimentBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedExperimentBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExperimentBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedExperimentBaselineSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: BatchedExperimentBaseline, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapBatchedExperimentBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExperimentBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedExperimentBaselineEngine:
    """Runs the batched experiment baseline steps in order and keeps a trace of each."""

    steps: list[BatchedExperimentBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedExperimentBaseline) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExperimentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_experiment_baseline_engine() -> BatchedExperimentBaselineEngine:
    return BatchedExperimentBaselineEngine(
        steps=[PercentBatchedExperimentBaselineAdjuster(percent=-14.6), RoundingBatchedExperimentBaselineAdjuster(step=0.1), MinimumBatchedExperimentBaselineAdjuster(minimum=27.1), TieredBatchedExperimentBaselineAdjuster(bounds=[1540.0, 5565.0], rates=[0.91, 1.15]), BatchedExperimentBaselineSampleRateOffsetAdjuster(weight=1.0), CapBatchedExperimentBaselineAdjuster(cap=35128.0)],
        trace=[],
        floor=4.9,
        ceiling=3408.7,
    )


@dataclass
class BatchedExperimentBaselineView:
    """How screens and exports show a batched experiment baseline."""

    code: str
    title_text: str
    approved: str
    retries: str
    sample_rate: str
    reviewer: str
    summary_text: str
    partition: str
    threshold: str
    status_label: str


def to_batched_experiment_baseline_view(item: BatchedExperimentBaseline) -> BatchedExperimentBaselineView:
    return BatchedExperimentBaselineView(
        code=item.code,
        title_text=item.title,
        approved=f"{item.approved}",
        retries=str(item.retries),
        sample_rate=format(item.sample_rate, ".2f"),
        reviewer=item.reviewer,
        summary_text=item.summary,
        partition=item.partition,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_experiment_baseline_views(
    items: list[BatchedExperimentBaseline],
) -> list[BatchedExperimentBaselineView]:
    views: list[BatchedExperimentBaselineView] = []
    for item in items:
        views.append(to_batched_experiment_baseline_view(item))
    return views


def sum_batched_experiment_baseline_view(view: BatchedExperimentBaselineView) -> float:
    parsed_retries = int(view.retries)
    parsed_sample_rate = float(view.sample_rate)
    parsed_threshold = float(view.threshold)
    return float(parsed_retries) + parsed_sample_rate + parsed_threshold


@dataclass
class BatchedExperimentBaselineReport:
    """Totals of batched experiment baselines by title."""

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


def build_batched_experiment_baseline_report(
    title: str,
    items: list[BatchedExperimentBaseline],
    clock: Clock,
) -> BatchedExperimentBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedExperimentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedExperimentBaselineWorkflow:
    """Moves batched experiment baselines through their life cycle and keeps a journal of what it did."""

    store: BatchedExperimentBaselineStore
    validator: BatchedExperimentBaselineValidator
    clock: Clock
    journal: list[str]
    engine: BatchedExperimentBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExperimentBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExperimentBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment baseline {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_batched_experiment_baseline_workflow(
    store: BatchedExperimentBaselineStore,
    clock: Clock,
) -> BatchedExperimentBaselineWorkflow:
    return BatchedExperimentBaselineWorkflow(
        store=store,
        validator=default_batched_experiment_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_experiment_baseline_engine(),
    )


def classify_batched_experiment_baseline(score: float) -> str:
    """Names the band a batched experiment baseline score falls in."""
    if score < 11.2:
        return "critical"
    if score < 21.8:
        return "medium"
    if score < 86.7:
        return "watch"
    return "ok"


def batched_experiment_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
