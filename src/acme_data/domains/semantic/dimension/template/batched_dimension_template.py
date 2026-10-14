"""Batched dimension templates: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.group.view_group import ViewGroup
from acme_data.domains.semantic.view.group.weighted_view_window import weighted_view_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedDimensionTemplateStatus(StrEnum):
    """Where a batched dimension template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedDimensionTemplate:
    """The record of a batched dimension template and its current status."""

    code: str
    label: str
    expires_at: int
    country: str
    accuracy: float
    job_id: str
    archived: bool
    status: BatchedDimensionTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDimensionTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedDimensionTemplateStatus) -> bool:
        match self.status:
            case BatchedDimensionTemplateStatus.DRAFT:
                match next_:
                    case BatchedDimensionTemplateStatus.CLOSED:
                        return True
                return False
            case BatchedDimensionTemplateStatus.PENDING:
                match next_:
                    case BatchedDimensionTemplateStatus.ACTIVE | BatchedDimensionTemplateStatus.SUSPENDED:
                        return True
                return False
            case BatchedDimensionTemplateStatus.ACTIVE:
                match next_:
                    case BatchedDimensionTemplateStatus.SUSPENDED:
                        return True
                return False
            case BatchedDimensionTemplateStatus.SUSPENDED:
                return next_ == BatchedDimensionTemplateStatus.CLOSED
        return False

    def move_to(self, next_: BatchedDimensionTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched dimension template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched dimension template'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.accuracy + float(self.expires_at), 2)

    def copy(self) -> BatchedDimensionTemplate:
        return BatchedDimensionTemplate(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            country=self.country,
            accuracy=self.accuracy,
            job_id=self.job_id,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_dimension_template(code: str, label: str) -> BatchedDimensionTemplate:
    """Starts a batched dimension template in status draft."""
    return BatchedDimensionTemplate(
        code=code,
        label=label,
        expires_at=0,
        country="",
        accuracy=0.0,
        job_id="",
        archived=False,
        status=BatchedDimensionTemplateStatus.DRAFT,
    )


class BatchedDimensionTemplateRule(Protocol):
    """A rule a batched dimension template must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDimensionTemplate) -> list[str]: ...


@dataclass
class BatchedDimensionTemplateRequiredCountryRule:
    message: str

    def check(self, item: BatchedDimensionTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDimensionTemplateCountryLengthRule:
    max_length: int

    def check(self, item: BatchedDimensionTemplate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDimensionTemplateRequiredCodeRule:
    message: str

    def check(self, item: BatchedDimensionTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDimensionTemplateValidator:
    """Runs every rule of a batched dimension template."""

    rules: list[BatchedDimensionTemplateRule]

    def validate(self, item: BatchedDimensionTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDimensionTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDimensionTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_dimension_template_validator() -> BatchedDimensionTemplateValidator:
    return BatchedDimensionTemplateValidator(
        rules=[BatchedDimensionTemplateRequiredCountryRule(message="batched dimension template needs this field"), BatchedDimensionTemplateCountryLengthRule(max_length=3600), BatchedDimensionTemplateRequiredCodeRule(message="batched dimension template needs a value")],
    )


class BatchedDimensionTemplateStore(Protocol):
    """Keeps batched dimension templates by code."""

    def find(self, code: str) -> BatchedDimensionTemplate | None: ...

    def save(self, item: BatchedDimensionTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDimensionTemplate]: ...


@dataclass
class MemoryBatchedDimensionTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDimensionTemplate]
    order: list[str]

    def find(self, code: str) -> BatchedDimensionTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDimensionTemplate) -> None:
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

    def list(self) -> list[BatchedDimensionTemplate]:
        out: list[BatchedDimensionTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_dimension_template_store() -> BatchedDimensionTemplateStore:
    return MemoryBatchedDimensionTemplateStore(items={}, order=[])


@dataclass
class CachedBatchedDimensionTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDimensionTemplateStore
    entries: dict[str, BatchedDimensionTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDimensionTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDimensionTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDimensionTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDimensionTemplate]:
        return self.inner.list()


def new_cached_batched_dimension_template_store(
    inner: MemoryBatchedDimensionTemplateStore,
    ttl: int,
    clock: Clock,
) -> BatchedDimensionTemplateStore:
    return CachedBatchedDimensionTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDimensionTemplateQuery:
    """Selects batched dimension templates. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDimensionTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDimensionTemplate]) -> list[BatchedDimensionTemplate]:
        matched: list[BatchedDimensionTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_dimension_templates(
    store: BatchedDimensionTemplateStore,
    query: BatchedDimensionTemplateQuery,
) -> list[BatchedDimensionTemplate]:
    return query.apply(store.list())


class BatchedDimensionTemplateModifier(Protocol):
    """One step of the batched dimension template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDimensionTemplate, value: float) -> float: ...


@dataclass
class MinimumBatchedDimensionTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedDimensionTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedDimensionTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDimensionTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedDimensionTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDimensionTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedDimensionTemplateEngine:
    """Runs the batched dimension template steps in order and keeps a trace of each."""

    steps: list[BatchedDimensionTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedDimensionTemplate) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedDimensionTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_dimension_template_engine() -> BatchedDimensionTemplateEngine:
    return BatchedDimensionTemplateEngine(
        steps=[MinimumBatchedDimensionTemplateAdjuster(minimum=31.5), RoundingBatchedDimensionTemplateAdjuster(step=0.5), TieredBatchedDimensionTemplateAdjuster(bounds=[4485.0, 5242.0], rates=[1.16, 0.8])],
        trace=[],
        floor=1.7,
        ceiling=54868.6,
    )


@dataclass
class BatchedDimensionTemplateReport:
    """Totals of batched dimension templates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_batched_dimension_template_report(
    title: str,
    items: list[BatchedDimensionTemplate],
    clock: Clock,
) -> BatchedDimensionTemplateReport:
    groups: dict[str, list[BatchedDimensionTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedDimensionTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return BatchedDimensionTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedDimensionTemplateService:
    """Moves batched dimension templates through their life cycle and keeps a journal of what it did."""

    store: BatchedDimensionTemplateStore
    validator: BatchedDimensionTemplateValidator
    clock: Clock
    journal: list[str]
    engine: BatchedDimensionTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched dimension template {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedDimensionTemplateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched dimension template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedDimensionTemplateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched dimension template {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_dimension_template_service(
    store: BatchedDimensionTemplateStore,
    clock: Clock,
) -> BatchedDimensionTemplateService:
    return BatchedDimensionTemplateService(
        store=store,
        validator=default_batched_dimension_template_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_dimension_template_engine(),
    )


def classify_batched_dimension_template(score: float) -> str:
    """Names the band a batched dimension template score falls in."""
    if score < 3.2:
        return "high"
    if score < 7.6:
        return "medium"
    if score < 21.7:
        return "minimal"
    if score < 41.5:
        return "elevated"
    return "low"


def batched_dimension_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_view_groups_for_template(items: list[ViewGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_batched_dimension_templates_from_group(items: list[ViewGroup]) -> list[BatchedDimensionTemplate]:
    out: list[BatchedDimensionTemplate] = []
    for item in items:
        derived = new_batched_dimension_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_batched_dimension_template(item: BatchedDimensionTemplate) -> float:
    return weighted_view_window_weight(1, True)
