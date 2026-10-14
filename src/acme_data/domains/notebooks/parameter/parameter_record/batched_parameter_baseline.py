"""Batched parameter baselines: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedParameterBaselineStatus(StrEnum):
    """Where a batched parameter baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedParameterBaseline:
    """The record of a batched parameter baseline and its current status."""

    code: str
    name: str
    category: str
    notes: str
    row_count: int
    archived: bool
    summary: str
    status: BatchedParameterBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedParameterBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedParameterBaselineStatus) -> bool:
        match self.status:
            case BatchedParameterBaselineStatus.NEW:
                match next_:
                    case BatchedParameterBaselineStatus.RUNNING:
                        return True
                return False
            case BatchedParameterBaselineStatus.QUEUED:
                match next_:
                    case BatchedParameterBaselineStatus.DONE:
                        return True
                return False
            case BatchedParameterBaselineStatus.RUNNING:
                return next_ == BatchedParameterBaselineStatus.FAILED
            case BatchedParameterBaselineStatus.DONE:
                return next_ == BatchedParameterBaselineStatus.FAILED
        return False

    def move_to(self, next_: BatchedParameterBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched parameter baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> BatchedParameterBaseline:
        return BatchedParameterBaseline(
            code=self.code,
            name=self.name,
            category=self.category,
            notes=self.notes,
            row_count=self.row_count,
            archived=self.archived,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_parameter_baseline(code: str, name: str) -> BatchedParameterBaseline:
    """Starts a batched parameter baseline in status new."""
    return BatchedParameterBaseline(
        code=code,
        name=name,
        category="",
        notes="",
        row_count=0,
        archived=False,
        summary="",
        status=BatchedParameterBaselineStatus.NEW,
    )


class BatchedParameterBaselineRule(Protocol):
    """A rule a batched parameter baseline must pass. Check returns its problems, or none."""

    def check(self, item: BatchedParameterBaseline) -> list[str]: ...


@dataclass
class BatchedParameterBaselineRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BatchedParameterBaseline) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedParameterBaselineCategoryLengthRule:
    max_length: int

    def check(self, item: BatchedParameterBaseline) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedParameterBaselineCodePrefixRule:
    prefix: str

    def check(self, item: BatchedParameterBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedParameterBaselineValidator:
    """Runs every rule of a batched parameter baseline."""

    rules: list[BatchedParameterBaselineRule]

    def validate(self, item: BatchedParameterBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedParameterBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedParameterBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_parameter_baseline_validator() -> BatchedParameterBaselineValidator:
    return BatchedParameterBaselineValidator(
        rules=[BatchedParameterBaselineRowCountRangeRule(min=64, max=120), BatchedParameterBaselineCategoryLengthRule(max_length=255), BatchedParameterBaselineCodePrefixRule(prefix="Q")],
    )


class BatchedParameterBaselineStore(Protocol):
    """Keeps batched parameter baselines by code."""

    def find(self, code: str) -> BatchedParameterBaseline | None: ...

    def save(self, item: BatchedParameterBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedParameterBaseline]: ...


@dataclass
class MemoryBatchedParameterBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedParameterBaseline]
    order: list[str]

    def find(self, code: str) -> BatchedParameterBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedParameterBaseline) -> None:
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

    def list(self) -> list[BatchedParameterBaseline]:
        out: list[BatchedParameterBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_parameter_baseline_store() -> BatchedParameterBaselineStore:
    return MemoryBatchedParameterBaselineStore(items={}, order=[])


@dataclass
class CachedBatchedParameterBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedParameterBaselineStore
    entries: dict[str, BatchedParameterBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedParameterBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedParameterBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedParameterBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedParameterBaseline]:
        return self.inner.list()


def new_cached_batched_parameter_baseline_store(
    inner: MemoryBatchedParameterBaselineStore,
    ttl: int,
    clock: Clock,
) -> BatchedParameterBaselineStore:
    return CachedBatchedParameterBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedParameterBaselineQuery:
    """Selects batched parameter baselines. Empty fields match all."""

    category: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedParameterBaseline) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedParameterBaseline]) -> list[BatchedParameterBaseline]:
        matched: list[BatchedParameterBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_parameter_baselines(
    store: BatchedParameterBaselineStore,
    query: BatchedParameterBaselineQuery,
) -> list[BatchedParameterBaseline]:
    return query.apply(store.list())


class BatchedParameterBaselineStep(Protocol):
    """One step of the batched parameter baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedParameterBaseline, value: float) -> float: ...


@dataclass
class FlaggedBatchedParameterBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedParameterBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedParameterBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedParameterBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryBatchedParameterBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: BatchedParameterBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedParameterBaselineRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: BatchedParameterBaseline, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingBatchedParameterBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedParameterBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedParameterBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedParameterBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedParameterBaselineEngine:
    """Runs the batched parameter baseline steps in order and keeps a trace of each."""

    steps: list[BatchedParameterBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedParameterBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedParameterBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_parameter_baseline_engine(flags: Registry) -> BatchedParameterBaselineEngine:
    return BatchedParameterBaselineEngine(
        steps=[FlaggedBatchedParameterBaselineAdjuster(flags=flags, flag="batched-parameter-baseline-weighted", percent=-4.7), CapBatchedParameterBaselineAdjuster(cap=24302.0), CategoryBatchedParameterBaselineAdjuster(factors={"east": 0.7, "central": 1.29, "south": 1.32}), BatchedParameterBaselineRowCountOffsetAdjuster(weight=1.69), RoundingBatchedParameterBaselineAdjuster(step=5.0), MinimumBatchedParameterBaselineAdjuster(minimum=36.1)],
        trace=[],
        floor=1.9,
        ceiling=2584.7,
    )


@dataclass
class BatchedParameterBaselineReport:
    """Totals of batched parameter baselines by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_batched_parameter_baseline_report(
    title: str,
    items: list[BatchedParameterBaseline],
    clock: Clock,
) -> BatchedParameterBaselineReport:
    groups: dict[str, list[BatchedParameterBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedParameterBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedParameterBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedParameterBaselineWorkflow:
    """Moves batched parameter baselines through their life cycle and keeps a journal of what it did."""

    store: BatchedParameterBaselineStore
    validator: BatchedParameterBaselineValidator
    clock: Clock
    journal: list[str]
    engine: BatchedParameterBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedParameterBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedParameterBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter baseline {code} not found")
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


def new_batched_parameter_baseline_workflow(
    store: BatchedParameterBaselineStore,
    clock: Clock,
    flags: Registry,
) -> BatchedParameterBaselineWorkflow:
    return BatchedParameterBaselineWorkflow(
        store=store,
        validator=default_batched_parameter_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_parameter_baseline_engine(flags),
    )


def batched_parameter_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89170.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89170.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_parameter_baseline_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_batched_parameter_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-parameter-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
