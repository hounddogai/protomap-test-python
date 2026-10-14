"""Legacy training run batches: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.notice.feature_view_notice import (
    FeatureViewNotice,
    classify_feature_view_notice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyTrainingRunBatchStatus(StrEnum):
    """Where a legacy training run batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyTrainingRunBatch:
    """The record of a legacy training run batch and its current status."""

    code: str
    name: str
    column: str
    budget: float
    unit: str
    minimum: float
    external_ref: str
    status: LegacyTrainingRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTrainingRunBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyTrainingRunBatchStatus) -> bool:
        match self.status:
            case LegacyTrainingRunBatchStatus.PROPOSED:
                match next_:
                    case LegacyTrainingRunBatchStatus.REJECTED:
                        return True
                return False
            case LegacyTrainingRunBatchStatus.APPROVED:
                match next_:
                    case LegacyTrainingRunBatchStatus.REJECTED | LegacyTrainingRunBatchStatus.WITHDRAWN:
                        return True
                return False
            case LegacyTrainingRunBatchStatus.REJECTED:
                return next_ == LegacyTrainingRunBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyTrainingRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy training run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.minimum + self.budget, 2)

    def copy(self) -> LegacyTrainingRunBatch:
        return LegacyTrainingRunBatch(
            code=self.code,
            name=self.name,
            column=self.column,
            budget=self.budget,
            unit=self.unit,
            minimum=self.minimum,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_training_run_batch(code: str, name: str) -> LegacyTrainingRunBatch:
    """Starts a legacy training run batch in status proposed."""
    return LegacyTrainingRunBatch(
        code=code,
        name=name,
        column="",
        budget=0.0,
        unit="",
        minimum=0.0,
        external_ref="",
        status=LegacyTrainingRunBatchStatus.PROPOSED,
    )


class LegacyTrainingRunBatchRule(Protocol):
    """A rule a legacy training run batch must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTrainingRunBatch) -> list[str]: ...


@dataclass
class LegacyTrainingRunBatchMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTrainingRunBatch) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class LegacyTrainingRunBatchColumnLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunBatch) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunBatchRequiredUnitRule:
    message: str

    def check(self, item: LegacyTrainingRunBatch) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunBatchValidator:
    """Runs every rule of a legacy training run batch."""

    rules: list[LegacyTrainingRunBatchRule]

    def validate(self, item: LegacyTrainingRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyTrainingRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTrainingRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_training_run_batch_validator() -> LegacyTrainingRunBatchValidator:
    return LegacyTrainingRunBatchValidator(
        rules=[LegacyTrainingRunBatchMinimumRangeRule(min=0.2, max=2490.3), LegacyTrainingRunBatchColumnLengthRule(max_length=120), LegacyTrainingRunBatchRequiredUnitRule(message="legacy training run batch needs this field")],
    )


class LegacyTrainingRunBatchStore(Protocol):
    """Keeps legacy training run batches by code."""

    def find(self, code: str) -> LegacyTrainingRunBatch | None: ...

    def save(self, item: LegacyTrainingRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTrainingRunBatch]: ...


@dataclass
class MemoryLegacyTrainingRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTrainingRunBatch]
    order: list[str]

    def find(self, code: str) -> LegacyTrainingRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTrainingRunBatch) -> None:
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

    def list(self) -> list[LegacyTrainingRunBatch]:
        out: list[LegacyTrainingRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_training_run_batch_store() -> LegacyTrainingRunBatchStore:
    return MemoryLegacyTrainingRunBatchStore(items={}, order=[])


@dataclass
class CachedLegacyTrainingRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTrainingRunBatchStore
    entries: dict[str, LegacyTrainingRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTrainingRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTrainingRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTrainingRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTrainingRunBatch]:
        return self.inner.list()


def new_cached_legacy_training_run_batch_store(
    inner: MemoryLegacyTrainingRunBatchStore,
    ttl: int,
    clock: Clock,
) -> LegacyTrainingRunBatchStore:
    return CachedLegacyTrainingRunBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTrainingRunBatchQuery:
    """Selects legacy training run batches. Empty fields match all."""

    unit: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTrainingRunBatch) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTrainingRunBatch]) -> list[LegacyTrainingRunBatch]:
        matched: list[LegacyTrainingRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_training_run_batches(
    store: LegacyTrainingRunBatchStore,
    query: LegacyTrainingRunBatchQuery,
) -> list[LegacyTrainingRunBatch]:
    return query.apply(store.list())


class LegacyTrainingRunBatchFactor(Protocol):
    """One step of the legacy training run batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTrainingRunBatch, value: float) -> float: ...


@dataclass
class LegacyTrainingRunBatchMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: LegacyTrainingRunBatch, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MinimumLegacyTrainingRunBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyTrainingRunBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyTrainingRunBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyTrainingRunBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyTrainingRunBatchEngine:
    """Runs the legacy training run batch steps in order and keeps a trace of each."""

    steps: list[LegacyTrainingRunBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyTrainingRunBatch) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[LegacyTrainingRunBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_training_run_batch_engine() -> LegacyTrainingRunBatchEngine:
    return LegacyTrainingRunBatchEngine(
        steps=[LegacyTrainingRunBatchMinimumOffsetAdjuster(weight=1.23), MinimumLegacyTrainingRunBatchAdjuster(minimum=20.4), CapLegacyTrainingRunBatchAdjuster(cap=15948.0)],
        trace=[],
        floor=2.4,
        ceiling=63634.1,
    )


@dataclass
class LegacyTrainingRunBatchView:
    """How screens and exports show a legacy training run batch."""

    code_text: str
    name_text: str
    column_text: str
    budget_text: str
    unit: str
    minimum: str
    external_ref: str
    status_label: str


def to_legacy_training_run_batch_view(item: LegacyTrainingRunBatch) -> LegacyTrainingRunBatchView:
    return LegacyTrainingRunBatchView(
        code_text=item.code,
        name_text=item.name,
        column_text=item.column,
        budget_text=format(item.budget, ".2f"),
        unit=truncate(item.unit, 64),
        minimum=format(item.minimum, ".2f"),
        external_ref=truncate(item.external_ref, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_training_run_batch_views(items: list[LegacyTrainingRunBatch]) -> list[LegacyTrainingRunBatchView]:
    views: list[LegacyTrainingRunBatchView] = []
    for item in items:
        views.append(to_legacy_training_run_batch_view(item))
    return views


def sum_legacy_training_run_batch_view(view: LegacyTrainingRunBatchView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_minimum = float(view.minimum)
    return parsed_budget + parsed_minimum


@dataclass
class LegacyTrainingRunBatchManager:
    """Moves legacy training run batches through their life cycle and keeps a journal of what it did."""

    store: LegacyTrainingRunBatchStore
    validator: LegacyTrainingRunBatchValidator
    clock: Clock
    journal: list[str]
    engine: LegacyTrainingRunBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTrainingRunBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTrainingRunBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run batch {code} not found")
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


def new_legacy_training_run_batch_manager(
    store: LegacyTrainingRunBatchStore,
    clock: Clock,
) -> LegacyTrainingRunBatchManager:
    return LegacyTrainingRunBatchManager(
        store=store,
        validator=default_legacy_training_run_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_training_run_batch_engine(),
    )


def legacy_training_run_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10878.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10878.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_training_run_batch(score: float) -> str:
    """Names the band a legacy training run batch score falls in."""
    if score < 32.5:
        return "critical"
    if score < 66.5:
        return "minimal"
    if score < 76.4:
        return "watch"
    return "elevated"


def legacy_training_run_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_feature_view_notices_for_batch(items: list[FeatureViewNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_legacy_training_run_batches_from_notice(items: list[FeatureViewNotice]) -> list[LegacyTrainingRunBatch]:
    out: list[LegacyTrainingRunBatch] = []
    for item in items:
        derived = new_legacy_training_run_batch(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_legacy_training_run_batch(item: LegacyTrainingRunBatch) -> str:
    return classify_feature_view_notice(item.net_total())
