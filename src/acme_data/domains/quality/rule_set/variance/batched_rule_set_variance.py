"""Batched rule set variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedRuleSetVarianceStatus(StrEnum):
    """Where a batched rule set variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedRuleSetVariance:
    """One batched rule set variance, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    row_count: int
    unit: str
    archived: bool
    status: BatchedRuleSetVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRuleSetVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedRuleSetVarianceStatus) -> bool:
        match self.status:
            case BatchedRuleSetVarianceStatus.CREATED:
                match next_:
                    case BatchedRuleSetVarianceStatus.PUBLISHED | BatchedRuleSetVarianceStatus.RETIRED:
                        return True
                return False
            case BatchedRuleSetVarianceStatus.VALIDATED:
                return next_ == BatchedRuleSetVarianceStatus.PUBLISHED or next_ == BatchedRuleSetVarianceStatus.RETIRED
            case BatchedRuleSetVarianceStatus.PUBLISHED:
                return next_ == BatchedRuleSetVarianceStatus.RETIRED
        return False

    def move_to(self, next_: BatchedRuleSetVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched rule set variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> BatchedRuleSetVariance:
        return BatchedRuleSetVariance(
            code=self.code,
            label=self.label,
            description=self.description,
            row_count=self.row_count,
            unit=self.unit,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_rule_set_variance(code: str, label: str) -> BatchedRuleSetVariance:
    """Starts a batched rule set variance in status created."""
    return BatchedRuleSetVariance(
        code=code,
        label=label,
        description="",
        row_count=0,
        unit="",
        archived=False,
        status=BatchedRuleSetVarianceStatus.CREATED,
    )


class BatchedRuleSetVarianceRule(Protocol):
    """A rule a batched rule set variance must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRuleSetVariance) -> list[str]: ...


@dataclass
class BatchedRuleSetVarianceLabelLengthRule:
    max_length: int

    def check(self, item: BatchedRuleSetVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRuleSetVarianceArchivedGuardRule:
    limit: int

    def check(self, item: BatchedRuleSetVariance) -> list[str]:
        if item.archived and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while archived"]
        return []


@dataclass
class BatchedRuleSetVarianceUnitLengthRule:
    max_length: int

    def check(self, item: BatchedRuleSetVariance) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRuleSetVarianceRequiredCodeRule:
    message: str

    def check(self, item: BatchedRuleSetVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRuleSetVarianceDescriptionLengthRule:
    max_length: int

    def check(self, item: BatchedRuleSetVariance) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRuleSetVarianceValidator:
    """Runs every rule of a batched rule set variance."""

    rules: list[BatchedRuleSetVarianceRule]

    def validate(self, item: BatchedRuleSetVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedRuleSetVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRuleSetVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_rule_set_variance_validator() -> BatchedRuleSetVarianceValidator:
    return BatchedRuleSetVarianceValidator(
        rules=[BatchedRuleSetVarianceLabelLengthRule(max_length=3600), BatchedRuleSetVarianceArchivedGuardRule(limit=80), BatchedRuleSetVarianceUnitLengthRule(max_length=1000), BatchedRuleSetVarianceRequiredCodeRule(message="batched rule set variance needs this field"), BatchedRuleSetVarianceDescriptionLengthRule(max_length=120)],
    )


class BatchedRuleSetVarianceStore(Protocol):
    """Keeps batched rule set variances by code."""

    def find(self, code: str) -> BatchedRuleSetVariance | None: ...

    def save(self, item: BatchedRuleSetVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRuleSetVariance]: ...


@dataclass
class MemoryBatchedRuleSetVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRuleSetVariance]
    order: list[str]

    def find(self, code: str) -> BatchedRuleSetVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRuleSetVariance) -> None:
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

    def list(self) -> list[BatchedRuleSetVariance]:
        out: list[BatchedRuleSetVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_rule_set_variance_store() -> BatchedRuleSetVarianceStore:
    return MemoryBatchedRuleSetVarianceStore(items={}, order=[])


@dataclass
class CachedBatchedRuleSetVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRuleSetVarianceStore
    entries: dict[str, BatchedRuleSetVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRuleSetVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRuleSetVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRuleSetVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRuleSetVariance]:
        return self.inner.list()


def new_cached_batched_rule_set_variance_store(
    inner: MemoryBatchedRuleSetVarianceStore,
    ttl: int,
    clock: Clock,
) -> BatchedRuleSetVarianceStore:
    return CachedBatchedRuleSetVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRuleSetVarianceQuery:
    """Selects batched rule set variances. Empty fields match all."""

    unit: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRuleSetVariance) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRuleSetVariance]) -> list[BatchedRuleSetVariance]:
        matched: list[BatchedRuleSetVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_rule_set_variances(
    store: BatchedRuleSetVarianceStore,
    query: BatchedRuleSetVarianceQuery,
) -> list[BatchedRuleSetVariance]:
    return query.apply(store.list())


class BatchedRuleSetVarianceStep(Protocol):
    """One step of the batched rule set variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRuleSetVariance, value: float) -> float: ...


@dataclass
class PercentBatchedRuleSetVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRuleSetVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitBatchedRuleSetVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: BatchedRuleSetVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedRuleSetVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRuleSetVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedRuleSetVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRuleSetVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedRuleSetVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRuleSetVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedRuleSetVarianceEngine:
    """Runs the batched rule set variance steps in order and keeps a trace of each."""

    steps: list[BatchedRuleSetVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedRuleSetVariance) -> float:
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

    def evaluate_all(self, items: list[BatchedRuleSetVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_rule_set_variance_engine() -> BatchedRuleSetVarianceEngine:
    return BatchedRuleSetVarianceEngine(
        steps=[PercentBatchedRuleSetVarianceAdjuster(percent=-9.9), UnitBatchedRuleSetVarianceAdjuster(factors={"online": 1.01}), RoundingBatchedRuleSetVarianceAdjuster(step=1.0), CapBatchedRuleSetVarianceAdjuster(cap=36190.0), TieredBatchedRuleSetVarianceAdjuster(bounds=[263.0, 1252.0, 3964.0, 4784.0], rates=[0.87, 1.15, 0.83, 1.09])],
        trace=[],
        floor=0.5,
        ceiling=73056.1,
    )


@dataclass
class BatchedRuleSetVarianceView:
    """How screens and exports show a batched rule set variance."""

    code_text: str
    label_text: str
    description: str
    row_count_text: str
    unit: str
    archived: str
    status_label: str


def to_batched_rule_set_variance_view(item: BatchedRuleSetVariance) -> BatchedRuleSetVarianceView:
    return BatchedRuleSetVarianceView(
        code_text=item.code,
        label_text=item.label,
        description=item.description,
        row_count_text=str(item.row_count),
        unit=item.unit,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_rule_set_variance_views(items: list[BatchedRuleSetVariance]) -> list[BatchedRuleSetVarianceView]:
    views: list[BatchedRuleSetVarianceView] = []
    for item in items:
        views.append(to_batched_rule_set_variance_view(item))
    return views


def sum_batched_rule_set_variance_view(view: BatchedRuleSetVarianceView) -> float:
    parsed_row_count = int(view.row_count_text)
    return float(parsed_row_count)


@dataclass
class BatchedRuleSetVarianceReport:
    """Totals of batched rule set variances by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_batched_rule_set_variance_report(
    title: str,
    items: list[BatchedRuleSetVariance],
    clock: Clock,
) -> BatchedRuleSetVarianceReport:
    groups: dict[str, list[BatchedRuleSetVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedRuleSetVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedRuleSetVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedRuleSetVarianceManager:
    """Moves batched rule set variances through their life cycle and keeps a journal of what it did."""

    store: BatchedRuleSetVarianceStore
    validator: BatchedRuleSetVarianceValidator
    clock: Clock
    journal: list[str]
    engine: BatchedRuleSetVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rule set variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedRuleSetVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rule set variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedRuleSetVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rule set variance {code} not found")
        result = self.engine.evaluate(item)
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


def new_batched_rule_set_variance_manager(
    store: BatchedRuleSetVarianceStore,
    clock: Clock,
) -> BatchedRuleSetVarianceManager:
    return BatchedRuleSetVarianceManager(
        store=store,
        validator=default_batched_rule_set_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_rule_set_variance_engine(),
    )


def batched_rule_set_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_rule_set_variance_code(code: str) -> str:
    """Puts a batched rule set variance code in its canonical BRSV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRSV-"):
        return clean
    return f"BRSV-{clean.replace(' ', '-')}"
