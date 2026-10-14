"""Batched quarantine segments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedQuarantineSegmentStatus(StrEnum):
    """Where a batched quarantine segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedQuarantineSegment:
    """One batched quarantine segment, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    description: str
    external_ref: str
    limit: int
    region: str
    cost: float
    reviewer: str
    status: BatchedQuarantineSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQuarantineSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedQuarantineSegmentStatus) -> bool:
        match self.status:
            case BatchedQuarantineSegmentStatus.IDLE:
                return next_ == BatchedQuarantineSegmentStatus.STOPPED
            case BatchedQuarantineSegmentStatus.WARMING:
                match next_:
                    case BatchedQuarantineSegmentStatus.STOPPED:
                        return True
                return False
            case BatchedQuarantineSegmentStatus.READY:
                return next_ == BatchedQuarantineSegmentStatus.DRAINING
            case BatchedQuarantineSegmentStatus.DRAINING:
                return next_ == BatchedQuarantineSegmentStatus.STOPPED
        return False

    def move_to(self, next_: BatchedQuarantineSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched quarantine segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched quarantine segment'} {self.code}"

    def projected_value(self) -> float:
        return round(self.budget + float(self.limit), 2)

    def copy(self) -> BatchedQuarantineSegment:
        return BatchedQuarantineSegment(
            code=self.code,
            label=self.label,
            budget=self.budget,
            description=self.description,
            external_ref=self.external_ref,
            limit=self.limit,
            region=self.region,
            cost=self.cost,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_quarantine_segment(code: str, label: str) -> BatchedQuarantineSegment:
    """Starts a batched quarantine segment in status idle."""
    return BatchedQuarantineSegment(
        code=code,
        label=label,
        budget=0.0,
        description="",
        external_ref="",
        limit=0,
        region="",
        cost=0.0,
        reviewer="",
        status=BatchedQuarantineSegmentStatus.IDLE,
    )


class BatchedQuarantineSegmentRule(Protocol):
    """A rule a batched quarantine segment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQuarantineSegment) -> list[str]: ...


@dataclass
class BatchedQuarantineSegmentCodePrefixRule:
    prefix: str

    def check(self, item: BatchedQuarantineSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedQuarantineSegmentRequiredDescriptionRule:
    message: str

    def check(self, item: BatchedQuarantineSegment) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQuarantineSegmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedQuarantineSegment) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedQuarantineSegmentValidator:
    """Runs every rule of a batched quarantine segment."""

    rules: list[BatchedQuarantineSegmentRule]

    def validate(self, item: BatchedQuarantineSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedQuarantineSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQuarantineSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_quarantine_segment_validator() -> BatchedQuarantineSegmentValidator:
    return BatchedQuarantineSegmentValidator(
        rules=[BatchedQuarantineSegmentCodePrefixRule(prefix="Q"), BatchedQuarantineSegmentRequiredDescriptionRule(message="batched quarantine segment needs this field"), BatchedQuarantineSegmentBudgetRangeRule(min=1.0, max=2923.9)],
    )


class BatchedQuarantineSegmentStore(Protocol):
    """Keeps batched quarantine segments by code."""

    def find(self, code: str) -> BatchedQuarantineSegment | None: ...

    def save(self, item: BatchedQuarantineSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQuarantineSegment]: ...


@dataclass
class MemoryBatchedQuarantineSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQuarantineSegment]
    order: list[str]

    def find(self, code: str) -> BatchedQuarantineSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQuarantineSegment) -> None:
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

    def list(self) -> list[BatchedQuarantineSegment]:
        out: list[BatchedQuarantineSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_quarantine_segment_store() -> BatchedQuarantineSegmentStore:
    return MemoryBatchedQuarantineSegmentStore(items={}, order=[])


@dataclass
class CachedBatchedQuarantineSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQuarantineSegmentStore
    entries: dict[str, BatchedQuarantineSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQuarantineSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQuarantineSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQuarantineSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQuarantineSegment]:
        return self.inner.list()


def new_cached_batched_quarantine_segment_store(
    inner: MemoryBatchedQuarantineSegmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedQuarantineSegmentStore:
    return CachedBatchedQuarantineSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQuarantineSegmentQuery:
    """Selects batched quarantine segments. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQuarantineSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQuarantineSegment]) -> list[BatchedQuarantineSegment]:
        matched: list[BatchedQuarantineSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_quarantine_segments(
    store: BatchedQuarantineSegmentStore,
    query: BatchedQuarantineSegmentQuery,
) -> list[BatchedQuarantineSegment]:
    return query.apply(store.list())


class BatchedQuarantineSegmentAdjuster(Protocol):
    """One step of the batched quarantine segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQuarantineSegment, value: float) -> float: ...


@dataclass
class PercentBatchedQuarantineSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedQuarantineSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBatchedQuarantineSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQuarantineSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedQuarantineSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedQuarantineSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedQuarantineSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQuarantineSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionBatchedQuarantineSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: BatchedQuarantineSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumBatchedQuarantineSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedQuarantineSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedQuarantineSegmentEngine:
    """Runs the batched quarantine segment steps in order and keeps a trace of each."""

    steps: list[BatchedQuarantineSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedQuarantineSegment) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedQuarantineSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_quarantine_segment_engine(flags: Registry) -> BatchedQuarantineSegmentEngine:
    return BatchedQuarantineSegmentEngine(
        steps=[PercentBatchedQuarantineSegmentAdjuster(percent=-3.3), FlaggedBatchedQuarantineSegmentAdjuster(flags=flags, flag="batched-quarantine-segment-batched", percent=-3.2), RoundingBatchedQuarantineSegmentAdjuster(step=0.1), TieredBatchedQuarantineSegmentAdjuster(bounds=[580.0, 7221.0, 9060.0, 9763.0], rates=[0.97, 0.81, 1.1, 1.04]), RegionBatchedQuarantineSegmentAdjuster(factors={"retail": 1.31, "central": 1.17}), MinimumBatchedQuarantineSegmentAdjuster(minimum=3.7)],
        trace=[],
        floor=2.5,
        ceiling=74643.2,
    )


@dataclass
class BatchedQuarantineSegmentView:
    """How screens and exports show a batched quarantine segment."""

    code: str
    label_text: str
    budget: str
    description: str
    external_ref: str
    limit: str
    region: str
    cost_text: str
    reviewer: str
    status_label: str


def to_batched_quarantine_segment_view(item: BatchedQuarantineSegment) -> BatchedQuarantineSegmentView:
    return BatchedQuarantineSegmentView(
        code=item.code,
        label_text=item.label,
        budget=format(item.budget, ".2f"),
        description=item.description,
        external_ref=item.external_ref,
        limit=str(item.limit),
        region=truncate(item.region, 80),
        cost_text=format(item.cost, ".2f"),
        reviewer=truncate(item.reviewer, 64),
        status_label=f"{item.status}".upper(),
    )


def to_batched_quarantine_segment_views(
    items: list[BatchedQuarantineSegment],
) -> list[BatchedQuarantineSegmentView]:
    views: list[BatchedQuarantineSegmentView] = []
    for item in items:
        views.append(to_batched_quarantine_segment_view(item))
    return views


def sum_batched_quarantine_segment_view(view: BatchedQuarantineSegmentView) -> float:
    parsed_budget = float(view.budget)
    parsed_limit = int(view.limit)
    parsed_cost = float(view.cost_text)
    return parsed_budget + float(parsed_limit) + parsed_cost


@dataclass
class BatchedQuarantineSegmentReport:
    """Totals of batched quarantine segments by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_batched_quarantine_segment_report(
    title: str,
    items: list[BatchedQuarantineSegment],
    clock: Clock,
) -> BatchedQuarantineSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedQuarantineSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedQuarantineSegmentDesk:
    """Moves batched quarantine segments through their life cycle and keeps a journal of what it did."""

    store: BatchedQuarantineSegmentStore
    validator: BatchedQuarantineSegmentValidator
    clock: Clock
    journal: list[str]
    engine: BatchedQuarantineSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched quarantine segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedQuarantineSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched quarantine segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedQuarantineSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched quarantine segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_batched_quarantine_segment_desk(
    store: BatchedQuarantineSegmentStore,
    clock: Clock,
    flags: Registry,
) -> BatchedQuarantineSegmentDesk:
    return BatchedQuarantineSegmentDesk(
        store=store,
        validator=default_batched_quarantine_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_quarantine_segment_engine(flags),
    )


def batched_quarantine_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def batched_quarantine_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85896.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85896.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_quarantine_segment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
