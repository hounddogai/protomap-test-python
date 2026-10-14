"""Manual retention batches: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualRetentionBatchStatus(StrEnum):
    """Where a manual retention batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualRetentionBatch:
    """A manual retention batch. Its code is unique within a tenant."""

    code: str
    name: str
    label: str
    created_at: int
    threshold: float
    status: ManualRetentionBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRetentionBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualRetentionBatchStatus) -> bool:
        match self.status:
            case ManualRetentionBatchStatus.OPEN:
                return next_ == ManualRetentionBatchStatus.RESOLVED
            case ManualRetentionBatchStatus.IN_REVIEW:
                return next_ == ManualRetentionBatchStatus.REOPENED
            case ManualRetentionBatchStatus.RESOLVED:
                match next_:
                    case ManualRetentionBatchStatus.REOPENED | ManualRetentionBatchStatus.ARCHIVED:
                        return True
                return False
            case ManualRetentionBatchStatus.REOPENED:
                match next_:
                    case ManualRetentionBatchStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRetentionBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual retention batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(float(self.created_at) * self.threshold, 2)

    def copy(self) -> ManualRetentionBatch:
        return ManualRetentionBatch(
            code=self.code,
            name=self.name,
            label=self.label,
            created_at=self.created_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_retention_batch(code: str, name: str) -> ManualRetentionBatch:
    """Starts a manual retention batch in status open."""
    return ManualRetentionBatch(
        code=code,
        name=name,
        label="",
        created_at=0,
        threshold=0.0,
        status=ManualRetentionBatchStatus.OPEN,
    )


class ManualRetentionBatchRule(Protocol):
    """A rule a manual retention batch must pass. Check returns its problems, or none."""

    def check(self, item: ManualRetentionBatch) -> list[str]: ...


@dataclass
class ManualRetentionBatchRequiredLabelRule:
    message: str

    def check(self, item: ManualRetentionBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRetentionBatchNameLengthRule:
    max_length: int

    def check(self, item: ManualRetentionBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRetentionBatchRequiredCodeRule:
    message: str

    def check(self, item: ManualRetentionBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRetentionBatchThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ManualRetentionBatch) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualRetentionBatchValidator:
    """Runs every rule of a manual retention batch."""

    rules: list[ManualRetentionBatchRule]

    def validate(self, item: ManualRetentionBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRetentionBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRetentionBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_retention_batch_validator() -> ManualRetentionBatchValidator:
    return ManualRetentionBatchValidator(
        rules=[ManualRetentionBatchRequiredLabelRule(message="manual retention batch needs a value"), ManualRetentionBatchNameLengthRule(max_length=86400), ManualRetentionBatchRequiredCodeRule(message="manual retention batch needs a value"), ManualRetentionBatchThresholdRangeRule(min=9.6, max=1545.2)],
    )


class ManualRetentionBatchStore(Protocol):
    """Keeps manual retention batches by code."""

    def find(self, code: str) -> ManualRetentionBatch | None: ...

    def save(self, item: ManualRetentionBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRetentionBatch]: ...


@dataclass
class MemoryManualRetentionBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRetentionBatch]
    order: list[str]

    def find(self, code: str) -> ManualRetentionBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRetentionBatch) -> None:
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

    def list(self) -> list[ManualRetentionBatch]:
        out: list[ManualRetentionBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_retention_batch_store() -> ManualRetentionBatchStore:
    return MemoryManualRetentionBatchStore(items={}, order=[])


@dataclass
class CachedManualRetentionBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRetentionBatchStore
    entries: dict[str, ManualRetentionBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRetentionBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRetentionBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRetentionBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRetentionBatch]:
        return self.inner.list()


def new_cached_manual_retention_batch_store(
    inner: MemoryManualRetentionBatchStore,
    ttl: int,
    clock: Clock,
) -> ManualRetentionBatchStore:
    return CachedManualRetentionBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRetentionBatchQuery:
    """Selects manual retention batches. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRetentionBatch) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRetentionBatch]) -> list[ManualRetentionBatch]:
        matched: list[ManualRetentionBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_retention_batches(
    store: ManualRetentionBatchStore,
    query: ManualRetentionBatchQuery,
) -> list[ManualRetentionBatch]:
    return query.apply(store.list())


class ManualRetentionBatchAdjuster(Protocol):
    """One step of the manual retention batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRetentionBatch, value: float) -> float: ...


@dataclass
class PercentManualRetentionBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualRetentionBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualRetentionBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualRetentionBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualRetentionBatchCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ManualRetentionBatch, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingManualRetentionBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRetentionBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualRetentionBatchEngine:
    """Runs the manual retention batch steps in order and keeps a trace of each."""

    steps: list[ManualRetentionBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualRetentionBatch) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRetentionBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_retention_batch_engine() -> ManualRetentionBatchEngine:
    return ManualRetentionBatchEngine(
        steps=[PercentManualRetentionBatchAdjuster(percent=15.8), MinimumManualRetentionBatchAdjuster(minimum=11.7), ManualRetentionBatchCreatedAtOffsetAdjuster(weight=1.87), RoundingManualRetentionBatchAdjuster(step=0.05)],
        trace=[],
        floor=2.7,
        ceiling=55489.0,
    )


@dataclass
class ManualRetentionBatchReport:
    """Totals of manual retention batches by name."""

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


def build_manual_retention_batch_report(
    title: str,
    items: list[ManualRetentionBatch],
    clock: Clock,
) -> ManualRetentionBatchReport:
    groups: dict[str, list[ManualRetentionBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualRetentionBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ManualRetentionBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualRetentionBatchCoordinator:
    """Moves manual retention batches through their life cycle and keeps a journal of what it did."""

    store: ManualRetentionBatchStore
    validator: ManualRetentionBatchValidator
    clock: Clock
    journal: list[str]
    engine: ManualRetentionBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual retention batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualRetentionBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual retention batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualRetentionBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual retention batch {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_retention_batch_coordinator(
    store: ManualRetentionBatchStore,
    clock: Clock,
) -> ManualRetentionBatchCoordinator:
    return ManualRetentionBatchCoordinator(
        store=store,
        validator=default_manual_retention_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_retention_batch_engine(),
    )


def manual_retention_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79856.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79856.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_retention_batch_code(code: str) -> str:
    """Puts a manual retention batch code in its canonical MRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRB-"):
        return clean
    return f"MRB-{clean.replace(' ', '-')}"


def probe_manual_retention_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-retention-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
