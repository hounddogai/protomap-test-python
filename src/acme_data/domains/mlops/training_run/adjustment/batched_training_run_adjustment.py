"""Batched training run adjustments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.mapping.rollback_mapping import rollback_mapping_bucket
from acme_data.domains.mlops.rollback.mapping.rollback_slot import RollbackSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedTrainingRunAdjustmentStatus(StrEnum):
    """Where a batched training run adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedTrainingRunAdjustment:
    """The record of a batched training run adjustment and its current status."""

    code: str
    label: str
    timezone: str
    column: str
    weight: float
    status: BatchedTrainingRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTrainingRunAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedTrainingRunAdjustmentStatus) -> bool:
        match self.status:
            case BatchedTrainingRunAdjustmentStatus.DRAFT:
                return next_ == BatchedTrainingRunAdjustmentStatus.PENDING or next_ == BatchedTrainingRunAdjustmentStatus.CLOSED
            case BatchedTrainingRunAdjustmentStatus.PENDING:
                match next_:
                    case BatchedTrainingRunAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case BatchedTrainingRunAdjustmentStatus.ACTIVE:
                match next_:
                    case BatchedTrainingRunAdjustmentStatus.SUSPENDED | BatchedTrainingRunAdjustmentStatus.CLOSED:
                        return True
                return False
            case BatchedTrainingRunAdjustmentStatus.SUSPENDED:
                return next_ == BatchedTrainingRunAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: BatchedTrainingRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched training run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched training run adjustment'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> BatchedTrainingRunAdjustment:
        return BatchedTrainingRunAdjustment(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            column=self.column,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_training_run_adjustment(code: str, label: str) -> BatchedTrainingRunAdjustment:
    """Starts a batched training run adjustment in status draft."""
    return BatchedTrainingRunAdjustment(
        code=code,
        label=label,
        timezone="",
        column="",
        weight=0.0,
        status=BatchedTrainingRunAdjustmentStatus.DRAFT,
    )


class BatchedTrainingRunAdjustmentRule(Protocol):
    """A rule a batched training run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTrainingRunAdjustment) -> list[str]: ...


@dataclass
class BatchedTrainingRunAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: BatchedTrainingRunAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTrainingRunAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: BatchedTrainingRunAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedTrainingRunAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: BatchedTrainingRunAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTrainingRunAdjustmentWeightRangeRule:
    min: float
    max: float

    def check(self, item: BatchedTrainingRunAdjustment) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class BatchedTrainingRunAdjustmentValidator:
    """Runs every rule of a batched training run adjustment."""

    rules: list[BatchedTrainingRunAdjustmentRule]

    def validate(self, item: BatchedTrainingRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedTrainingRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTrainingRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_training_run_adjustment_validator() -> BatchedTrainingRunAdjustmentValidator:
    return BatchedTrainingRunAdjustmentValidator(
        rules=[BatchedTrainingRunAdjustmentRequiredCodeRule(message="batched training run adjustment needs an entry"), BatchedTrainingRunAdjustmentCodePrefixRule(prefix="REF"), BatchedTrainingRunAdjustmentCodeLengthRule(max_length=86400), BatchedTrainingRunAdjustmentWeightRangeRule(min=8.0, max=1705.7)],
    )


class BatchedTrainingRunAdjustmentStore(Protocol):
    """Keeps batched training run adjustments by code."""

    def find(self, code: str) -> BatchedTrainingRunAdjustment | None: ...

    def save(self, item: BatchedTrainingRunAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTrainingRunAdjustment]: ...


@dataclass
class MemoryBatchedTrainingRunAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTrainingRunAdjustment]
    order: list[str]

    def find(self, code: str) -> BatchedTrainingRunAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTrainingRunAdjustment) -> None:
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

    def list(self) -> list[BatchedTrainingRunAdjustment]:
        out: list[BatchedTrainingRunAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_training_run_adjustment_store() -> BatchedTrainingRunAdjustmentStore:
    return MemoryBatchedTrainingRunAdjustmentStore(items={}, order=[])


@dataclass
class CachedBatchedTrainingRunAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTrainingRunAdjustmentStore
    entries: dict[str, BatchedTrainingRunAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTrainingRunAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTrainingRunAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTrainingRunAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTrainingRunAdjustment]:
        return self.inner.list()


def new_cached_batched_training_run_adjustment_store(
    inner: MemoryBatchedTrainingRunAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedTrainingRunAdjustmentStore:
    return CachedBatchedTrainingRunAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTrainingRunAdjustmentQuery:
    """Selects batched training run adjustments. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTrainingRunAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTrainingRunAdjustment]) -> list[BatchedTrainingRunAdjustment]:
        matched: list[BatchedTrainingRunAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_training_run_adjustments(
    store: BatchedTrainingRunAdjustmentStore,
    query: BatchedTrainingRunAdjustmentQuery,
) -> list[BatchedTrainingRunAdjustment]:
    return query.apply(store.list())


class BatchedTrainingRunAdjustmentAdjuster(Protocol):
    """One step of the batched training run adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTrainingRunAdjustment, value: float) -> float: ...


@dataclass
class LabelBatchedTrainingRunAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedTrainingRunAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedTrainingRunAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedTrainingRunAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedTrainingRunAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedTrainingRunAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedTrainingRunAdjustmentWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: BatchedTrainingRunAdjustment, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredBatchedTrainingRunAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedTrainingRunAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedTrainingRunAdjustmentEngine:
    """Runs the batched training run adjustment steps in order and keeps a trace of each."""

    steps: list[BatchedTrainingRunAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedTrainingRunAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedTrainingRunAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_training_run_adjustment_engine() -> BatchedTrainingRunAdjustmentEngine:
    return BatchedTrainingRunAdjustmentEngine(
        steps=[LabelBatchedTrainingRunAdjustmentAdjuster(factors={"central": 1.34, "north": 1.22, "retail": 1.39}), PercentBatchedTrainingRunAdjustmentAdjuster(percent=-10.7), MinimumBatchedTrainingRunAdjustmentAdjuster(minimum=48.8), BatchedTrainingRunAdjustmentWeightOffsetAdjuster(weight=0.43), TieredBatchedTrainingRunAdjustmentAdjuster(bounds=[1771.0, 3042.0, 4264.0, 7814.0], rates=[1.15, 1.14, 1.1, 1.11])],
        trace=[],
        floor=1.5,
        ceiling=81304.5,
    )


@dataclass
class BatchedTrainingRunAdjustmentView:
    """How screens and exports show a batched training run adjustment."""

    code_text: str
    label: str
    timezone: str
    column_text: str
    weight: str
    status_label: str


def to_batched_training_run_adjustment_view(item: BatchedTrainingRunAdjustment) -> BatchedTrainingRunAdjustmentView:
    return BatchedTrainingRunAdjustmentView(
        code_text=item.code,
        label=item.label,
        timezone=truncate(item.timezone, 40),
        column_text=item.column,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_training_run_adjustment_views(
    items: list[BatchedTrainingRunAdjustment],
) -> list[BatchedTrainingRunAdjustmentView]:
    views: list[BatchedTrainingRunAdjustmentView] = []
    for item in items:
        views.append(to_batched_training_run_adjustment_view(item))
    return views


def sum_batched_training_run_adjustment_view(view: BatchedTrainingRunAdjustmentView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class BatchedTrainingRunAdjustmentReport:
    """Totals of batched training run adjustments by label."""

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


def build_batched_training_run_adjustment_report(
    title: str,
    items: list[BatchedTrainingRunAdjustment],
    clock: Clock,
) -> BatchedTrainingRunAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedTrainingRunAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedTrainingRunAdjustmentDesk:
    """Moves batched training run adjustments through their life cycle and keeps a journal of what it did."""

    store: BatchedTrainingRunAdjustmentStore
    validator: BatchedTrainingRunAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: BatchedTrainingRunAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched training run adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedTrainingRunAdjustmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched training run adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedTrainingRunAdjustmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched training run adjustment {code} not found")
        result = self.engine.compute(item)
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


def new_batched_training_run_adjustment_desk(
    store: BatchedTrainingRunAdjustmentStore,
    clock: Clock,
) -> BatchedTrainingRunAdjustmentDesk:
    return BatchedTrainingRunAdjustmentDesk(
        store=store,
        validator=default_batched_training_run_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_training_run_adjustment_engine(),
    )


def classify_batched_training_run_adjustment(score: float) -> str:
    """Names the band a batched training run adjustment score falls in."""
    if score < 32.0:
        return "high"
    if score < 61.8:
        return "minimal"
    if score < 77.9:
        return "elevated"
    return "critical"


def batched_training_run_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_training_run_adjustment_code(code: str) -> str:
    """Puts a batched training run adjustment code in its canonical BTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTRA-"):
        return clean
    return f"BTRA-{clean.replace(' ', '-')}"


def batched_training_run_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45724.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45724.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rollback_slots_for_adjustment(items: list[RollbackSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_batched_training_run_adjustments_from_slot(
    items: list[RollbackSlot],
) -> list[BatchedTrainingRunAdjustment]:
    out: list[BatchedTrainingRunAdjustment] = []
    for item in items:
        derived = new_batched_training_run_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_batched_training_run_adjustment(item: BatchedTrainingRunAdjustment) -> str:
    return rollback_mapping_bucket(item.measured_value())
