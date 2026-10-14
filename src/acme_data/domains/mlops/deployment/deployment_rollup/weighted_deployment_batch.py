"""Weighted deployment batches: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_adjustment.evaluation_reservation import (
    normalize_evaluation_reservation_code,
)
from acme_data.domains.mlops.evaluation.evaluation_adjustment.primary_evaluation_adjustment import (
    PrimaryEvaluationAdjustment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDeploymentBatchStatus(StrEnum):
    """Where a weighted deployment batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedDeploymentBatch:
    """The record of a weighted deployment batch and its current status."""

    code: str
    title: str
    active: bool
    row_count: int
    job_id: str
    cost: float
    discount: float
    status: WeightedDeploymentBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentBatchStatus) -> bool:
        match self.status:
            case WeightedDeploymentBatchStatus.DRAFT:
                match next_:
                    case WeightedDeploymentBatchStatus.PENDING:
                        return True
                return False
            case WeightedDeploymentBatchStatus.PENDING:
                return next_ == WeightedDeploymentBatchStatus.SUSPENDED or next_ == WeightedDeploymentBatchStatus.CLOSED
            case WeightedDeploymentBatchStatus.ACTIVE:
                match next_:
                    case WeightedDeploymentBatchStatus.CLOSED:
                        return True
                return False
            case WeightedDeploymentBatchStatus.SUSPENDED:
                match next_:
                    case WeightedDeploymentBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeploymentBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted deployment batch'} {self.code}"

    def net_volume(self) -> float:
        return round(self.discount - self.cost, 2)

    def copy(self) -> WeightedDeploymentBatch:
        return WeightedDeploymentBatch(
            code=self.code,
            title=self.title,
            active=self.active,
            row_count=self.row_count,
            job_id=self.job_id,
            cost=self.cost,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_deployment_batch(code: str, title: str) -> WeightedDeploymentBatch:
    """Starts a weighted deployment batch in status draft."""
    return WeightedDeploymentBatch(
        code=code,
        title=title,
        active=False,
        row_count=0,
        job_id="",
        cost=0.0,
        discount=0.0,
        status=WeightedDeploymentBatchStatus.DRAFT,
    )


class WeightedDeploymentBatchRule(Protocol):
    """A rule a weighted deployment batch must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDeploymentBatch) -> list[str]: ...


@dataclass
class WeightedDeploymentBatchRequiredCodeRule:
    message: str

    def check(self, item: WeightedDeploymentBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDeploymentBatchActiveGuardRule:
    limit: int

    def check(self, item: WeightedDeploymentBatch) -> list[str]:
        if item.active and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while active"]
        return []


@dataclass
class WeightedDeploymentBatchJobIdLengthRule:
    max_length: int

    def check(self, item: WeightedDeploymentBatch) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDeploymentBatchValidator:
    """Runs every rule of a weighted deployment batch."""

    rules: list[WeightedDeploymentBatchRule]

    def validate(self, item: WeightedDeploymentBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedDeploymentBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDeploymentBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_deployment_batch_validator() -> WeightedDeploymentBatchValidator:
    return WeightedDeploymentBatchValidator(
        rules=[WeightedDeploymentBatchRequiredCodeRule(message="weighted deployment batch needs an entry"), WeightedDeploymentBatchActiveGuardRule(limit=3600), WeightedDeploymentBatchJobIdLengthRule(max_length=120)],
    )


class WeightedDeploymentBatchStore(Protocol):
    """Keeps weighted deployment batches by code."""

    def find(self, code: str) -> WeightedDeploymentBatch | None: ...

    def save(self, item: WeightedDeploymentBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeploymentBatch]: ...


@dataclass
class MemoryWeightedDeploymentBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeploymentBatch]
    order: list[str]

    def find(self, code: str) -> WeightedDeploymentBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeploymentBatch) -> None:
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

    def list(self) -> list[WeightedDeploymentBatch]:
        out: list[WeightedDeploymentBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_deployment_batch_store() -> WeightedDeploymentBatchStore:
    return MemoryWeightedDeploymentBatchStore(items={}, order=[])


@dataclass
class CachedWeightedDeploymentBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeploymentBatchStore
    entries: dict[str, WeightedDeploymentBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeploymentBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeploymentBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeploymentBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeploymentBatch]:
        return self.inner.list()


def new_cached_weighted_deployment_batch_store(
    inner: MemoryWeightedDeploymentBatchStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeploymentBatchStore:
    return CachedWeightedDeploymentBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeploymentBatchQuery:
    """Selects weighted deployment batches. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeploymentBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeploymentBatch]) -> list[WeightedDeploymentBatch]:
        matched: list[WeightedDeploymentBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_deployment_batches(
    store: WeightedDeploymentBatchStore,
    query: WeightedDeploymentBatchQuery,
) -> list[WeightedDeploymentBatch]:
    return query.apply(store.list())


class WeightedDeploymentBatchStep(Protocol):
    """One step of the weighted deployment batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDeploymentBatch, value: float) -> float: ...


@dataclass
class TieredWeightedDeploymentBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedDeploymentBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedDeploymentBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDeploymentBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDeploymentBatchCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: WeightedDeploymentBatch, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class RoundingWeightedDeploymentBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedDeploymentBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleWeightedDeploymentBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedDeploymentBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedDeploymentBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedDeploymentBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedDeploymentBatchEngine:
    """Runs the weighted deployment batch steps in order and keeps a trace of each."""

    steps: list[WeightedDeploymentBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedDeploymentBatch) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[WeightedDeploymentBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_deployment_batch_engine(flags: Registry) -> WeightedDeploymentBatchEngine:
    return WeightedDeploymentBatchEngine(
        steps=[TieredWeightedDeploymentBatchAdjuster(bounds=[2098.0, 3014.0, 5479.0, 9903.0], rates=[1.12, 1.05, 1.19, 1.12]), FlaggedWeightedDeploymentBatchAdjuster(flags=flags, flag="weighted-deployment-batch-rolling", percent=6.9), WeightedDeploymentBatchCostOffsetAdjuster(weight=0.94), RoundingWeightedDeploymentBatchAdjuster(step=5.0), TitleWeightedDeploymentBatchAdjuster(factors={"online": 1.35, "north": 0.79}), MinimumWeightedDeploymentBatchAdjuster(minimum=14.0)],
        trace=[],
        floor=4.8,
        ceiling=89968.9,
    )


@dataclass
class WeightedDeploymentBatchView:
    """How screens and exports show a weighted deployment batch."""

    code: str
    title_text: str
    active: str
    row_count: str
    job_id: str
    cost: str
    discount: str
    status_label: str


def to_weighted_deployment_batch_view(item: WeightedDeploymentBatch) -> WeightedDeploymentBatchView:
    return WeightedDeploymentBatchView(
        code=item.code,
        title_text=item.title,
        active=f"{item.active}",
        row_count=str(item.row_count),
        job_id=item.job_id,
        cost=format(item.cost, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_deployment_batch_views(items: list[WeightedDeploymentBatch]) -> list[WeightedDeploymentBatchView]:
    views: list[WeightedDeploymentBatchView] = []
    for item in items:
        views.append(to_weighted_deployment_batch_view(item))
    return views


def sum_weighted_deployment_batch_view(view: WeightedDeploymentBatchView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_cost = float(view.cost)
    parsed_discount = float(view.discount)
    return float(parsed_row_count) + parsed_cost + parsed_discount


@dataclass
class WeightedDeploymentBatchReport:
    """Totals of weighted deployment batches by title."""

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


def build_weighted_deployment_batch_report(
    title: str,
    items: list[WeightedDeploymentBatch],
    clock: Clock,
) -> WeightedDeploymentBatchReport:
    groups: dict[str, list[WeightedDeploymentBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedDeploymentBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return WeightedDeploymentBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_deployment_batch_code(code: str) -> str:
    """Puts a weighted deployment batch code in its canonical WDB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDB-"):
        return clean
    return f"WDB-{clean.replace(' ', '-')}"


def probe_weighted_deployment_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-deployment-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_evaluation_adjustments_for_batch(
    items: list[PrimaryEvaluationAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_weighted_deployment_batches_from_adjustment(
    items: list[PrimaryEvaluationAdjustment],
) -> list[WeightedDeploymentBatch]:
    out: list[WeightedDeploymentBatch] = []
    for item in items:
        derived = new_weighted_deployment_batch(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_weighted_deployment_batch(item: WeightedDeploymentBatch) -> str:
    return normalize_evaluation_reservation_code(item.code)
