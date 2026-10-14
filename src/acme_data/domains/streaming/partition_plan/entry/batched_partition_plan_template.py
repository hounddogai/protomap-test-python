"""Batched partition plan templates: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedPartitionPlanTemplateStatus(StrEnum):
    """Where a batched partition plan template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedPartitionPlanTemplate:
    """One batched partition plan template, with what the planners need to act on it."""

    code: str
    title: str
    batch_size: int
    weight: float
    starts_at: int
    status: BatchedPartitionPlanTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPartitionPlanTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPartitionPlanTemplateStatus) -> bool:
        match self.status:
            case BatchedPartitionPlanTemplateStatus.REQUESTED:
                return next_ == BatchedPartitionPlanTemplateStatus.GRANTED or next_ == BatchedPartitionPlanTemplateStatus.REVOKED
            case BatchedPartitionPlanTemplateStatus.GRANTED:
                match next_:
                    case BatchedPartitionPlanTemplateStatus.REVOKED:
                        return True
                return False
            case BatchedPartitionPlanTemplateStatus.REVOKED:
                return next_ == BatchedPartitionPlanTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedPartitionPlanTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched partition plan template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_exposure(self) -> float:
        return round(self.weight - float(self.starts_at), 2)

    def copy(self) -> BatchedPartitionPlanTemplate:
        return BatchedPartitionPlanTemplate(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            weight=self.weight,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_partition_plan_template(code: str, title: str) -> BatchedPartitionPlanTemplate:
    """Starts a batched partition plan template in status requested."""
    return BatchedPartitionPlanTemplate(
        code=code,
        title=title,
        batch_size=0,
        weight=0.0,
        starts_at=0,
        status=BatchedPartitionPlanTemplateStatus.REQUESTED,
    )


class BatchedPartitionPlanTemplateRule(Protocol):
    """A rule a batched partition plan template must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPartitionPlanTemplate) -> list[str]: ...


@dataclass
class BatchedPartitionPlanTemplateRequiredTitleRule:
    message: str

    def check(self, item: BatchedPartitionPlanTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanTemplateWeightRangeRule:
    min: float
    max: float

    def check(self, item: BatchedPartitionPlanTemplate) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class BatchedPartitionPlanTemplateCodePrefixRule:
    prefix: str

    def check(self, item: BatchedPartitionPlanTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedPartitionPlanTemplateCodeLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanTemplateValidator:
    """Runs every rule of a batched partition plan template."""

    rules: list[BatchedPartitionPlanTemplateRule]

    def validate(self, item: BatchedPartitionPlanTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedPartitionPlanTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPartitionPlanTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_partition_plan_template_validator() -> BatchedPartitionPlanTemplateValidator:
    return BatchedPartitionPlanTemplateValidator(
        rules=[BatchedPartitionPlanTemplateRequiredTitleRule(message="batched partition plan template needs an entry"), BatchedPartitionPlanTemplateWeightRangeRule(min=3.4, max=4274.0), BatchedPartitionPlanTemplateCodePrefixRule(prefix="ACM"), BatchedPartitionPlanTemplateCodeLengthRule(max_length=120)],
    )


class BatchedPartitionPlanTemplateStore(Protocol):
    """Keeps batched partition plan templates by code."""

    def find(self, code: str) -> BatchedPartitionPlanTemplate | None: ...

    def save(self, item: BatchedPartitionPlanTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPartitionPlanTemplate]: ...


@dataclass
class MemoryBatchedPartitionPlanTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPartitionPlanTemplate]
    order: list[str]

    def find(self, code: str) -> BatchedPartitionPlanTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPartitionPlanTemplate) -> None:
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

    def list(self) -> list[BatchedPartitionPlanTemplate]:
        out: list[BatchedPartitionPlanTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_partition_plan_template_store() -> BatchedPartitionPlanTemplateStore:
    return MemoryBatchedPartitionPlanTemplateStore(items={}, order=[])


@dataclass
class CachedBatchedPartitionPlanTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPartitionPlanTemplateStore
    entries: dict[str, BatchedPartitionPlanTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPartitionPlanTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPartitionPlanTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPartitionPlanTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPartitionPlanTemplate]:
        return self.inner.list()


def new_cached_batched_partition_plan_template_store(
    inner: MemoryBatchedPartitionPlanTemplateStore,
    ttl: int,
    clock: Clock,
) -> BatchedPartitionPlanTemplateStore:
    return CachedBatchedPartitionPlanTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPartitionPlanTemplateQuery:
    """Selects batched partition plan templates. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPartitionPlanTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPartitionPlanTemplate]) -> list[BatchedPartitionPlanTemplate]:
        matched: list[BatchedPartitionPlanTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_partition_plan_templates(
    store: BatchedPartitionPlanTemplateStore,
    query: BatchedPartitionPlanTemplateQuery,
) -> list[BatchedPartitionPlanTemplate]:
    return query.apply(store.list())


class BatchedPartitionPlanTemplateModifier(Protocol):
    """One step of the batched partition plan template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedPartitionPlanTemplate, value: float) -> float: ...


@dataclass
class PercentBatchedPartitionPlanTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedPartitionPlanTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedPartitionPlanTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedPartitionPlanTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedPartitionPlanTemplateStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: BatchedPartitionPlanTemplate, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredBatchedPartitionPlanTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedPartitionPlanTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedPartitionPlanTemplateEngine:
    """Runs the batched partition plan template steps in order and keeps a trace of each."""

    steps: list[BatchedPartitionPlanTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedPartitionPlanTemplate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedPartitionPlanTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_partition_plan_template_engine() -> BatchedPartitionPlanTemplateEngine:
    return BatchedPartitionPlanTemplateEngine(
        steps=[PercentBatchedPartitionPlanTemplateAdjuster(percent=0.9), MinimumBatchedPartitionPlanTemplateAdjuster(minimum=35.1), BatchedPartitionPlanTemplateStartsAtOffsetAdjuster(weight=0.8), TieredBatchedPartitionPlanTemplateAdjuster(bounds=[1508.0, 5246.0, 5462.0, 7958.0], rates=[0.9, 1.14, 1.1, 1.01])],
        trace=[],
        floor=1.1,
        ceiling=63100.0,
    )


@dataclass
class BatchedPartitionPlanTemplateReport:
    """Totals of batched partition plan templates by title."""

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


def build_batched_partition_plan_template_report(
    title: str,
    items: list[BatchedPartitionPlanTemplate],
    clock: Clock,
) -> BatchedPartitionPlanTemplateReport:
    groups: dict[str, list[BatchedPartitionPlanTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedPartitionPlanTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return BatchedPartitionPlanTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedPartitionPlanTemplateWorkflow:
    """Moves batched partition plan templates through their life cycle and keeps a journal of what it did."""

    store: BatchedPartitionPlanTemplateStore
    validator: BatchedPartitionPlanTemplateValidator
    clock: Clock
    journal: list[str]
    engine: BatchedPartitionPlanTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan template {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPartitionPlanTemplateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPartitionPlanTemplateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan template {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_partition_plan_template_workflow(
    store: BatchedPartitionPlanTemplateStore,
    clock: Clock,
) -> BatchedPartitionPlanTemplateWorkflow:
    return BatchedPartitionPlanTemplateWorkflow(
        store=store,
        validator=default_batched_partition_plan_template_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_partition_plan_template_engine(),
    )


def batched_partition_plan_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_batched_partition_plan_template_code(code: str) -> str:
    """Puts a batched partition plan template code in its canonical BPPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BPPT-"):
        return clean
    return f"BPPT-{clean.replace(' ', '-')}"


def batched_partition_plan_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99526.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99526.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_partition_plan_template(score: float) -> str:
    """Names the band a batched partition plan template score falls in."""
    if score < 47.2:
        return "medium"
    if score < 94.9:
        return "critical"
    return "low"
