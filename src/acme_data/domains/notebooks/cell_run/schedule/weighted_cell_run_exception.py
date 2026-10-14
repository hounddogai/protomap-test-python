"""Weighted cell run exceptions: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.milestone.default_notebook_bundle import (
    DefaultNotebookBundle,
    classify_default_notebook_bundle,
)
from acme_data.domains.notebooks.schedule.variance.global_schedule_draft import GlobalScheduleDraft
from acme_data.domains.notebooks.schedule.variance.rolling_schedule_variance import (
    normalize_rolling_schedule_variance_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedCellRunExceptionStatus(StrEnum):
    """Where a weighted cell run exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedCellRunException:
    """The record of a weighted cell run exception and its current status."""

    code: str
    title: str
    country: str
    sequence: int
    column: str
    dataset_id: str
    maximum: float
    null_ratio: float
    status: WeightedCellRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCellRunExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedCellRunExceptionStatus) -> bool:
        match self.status:
            case WeightedCellRunExceptionStatus.PLANNED:
                match next_:
                    case WeightedCellRunExceptionStatus.SCHEDULED:
                        return True
                return False
            case WeightedCellRunExceptionStatus.SCHEDULED:
                match next_:
                    case WeightedCellRunExceptionStatus.COMPLETED | WeightedCellRunExceptionStatus.CANCELLED:
                        return True
                return False
            case WeightedCellRunExceptionStatus.IN_PROGRESS:
                match next_:
                    case WeightedCellRunExceptionStatus.CANCELLED:
                        return True
                return False
            case WeightedCellRunExceptionStatus.COMPLETED:
                return next_ == WeightedCellRunExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedCellRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cell run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.sequence) + self.null_ratio, 2)

    def copy(self) -> WeightedCellRunException:
        return WeightedCellRunException(
            code=self.code,
            title=self.title,
            country=self.country,
            sequence=self.sequence,
            column=self.column,
            dataset_id=self.dataset_id,
            maximum=self.maximum,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_cell_run_exception(code: str, title: str) -> WeightedCellRunException:
    """Starts a weighted cell run exception in status planned."""
    return WeightedCellRunException(
        code=code,
        title=title,
        country="",
        sequence=0,
        column="",
        dataset_id="",
        maximum=0.0,
        null_ratio=0.0,
        status=WeightedCellRunExceptionStatus.PLANNED,
    )


class WeightedCellRunExceptionRule(Protocol):
    """A rule a weighted cell run exception must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCellRunException) -> list[str]: ...


@dataclass
class WeightedCellRunExceptionCountryLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunException) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunExceptionSequenceRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCellRunException) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class WeightedCellRunExceptionTitleLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunExceptionRequiredCountryRule:
    message: str

    def check(self, item: WeightedCellRunException) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCellRunExceptionRequiredColumnRule:
    message: str

    def check(self, item: WeightedCellRunException) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCellRunExceptionValidator:
    """Runs every rule of a weighted cell run exception."""

    rules: list[WeightedCellRunExceptionRule]

    def validate(self, item: WeightedCellRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCellRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCellRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cell_run_exception_validator() -> WeightedCellRunExceptionValidator:
    return WeightedCellRunExceptionValidator(
        rules=[WeightedCellRunExceptionCountryLengthRule(max_length=64), WeightedCellRunExceptionSequenceRangeRule(min=80, max=86400), WeightedCellRunExceptionTitleLengthRule(max_length=120), WeightedCellRunExceptionRequiredCountryRule(message="weighted cell run exception needs a value"), WeightedCellRunExceptionRequiredColumnRule(message="weighted cell run exception needs an entry")],
    )


class WeightedCellRunExceptionStore(Protocol):
    """Keeps weighted cell run exceptions by code."""

    def find(self, code: str) -> WeightedCellRunException | None: ...

    def save(self, item: WeightedCellRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCellRunException]: ...


@dataclass
class MemoryWeightedCellRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCellRunException]
    order: list[str]

    def find(self, code: str) -> WeightedCellRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCellRunException) -> None:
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

    def list(self) -> list[WeightedCellRunException]:
        out: list[WeightedCellRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cell_run_exception_store() -> WeightedCellRunExceptionStore:
    return MemoryWeightedCellRunExceptionStore(items={}, order=[])


@dataclass
class CachedWeightedCellRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCellRunExceptionStore
    entries: dict[str, WeightedCellRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCellRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCellRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCellRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCellRunException]:
        return self.inner.list()


def new_cached_weighted_cell_run_exception_store(
    inner: MemoryWeightedCellRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> WeightedCellRunExceptionStore:
    return CachedWeightedCellRunExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCellRunExceptionQuery:
    """Selects weighted cell run exceptions. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCellRunException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCellRunException]) -> list[WeightedCellRunException]:
        matched: list[WeightedCellRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cell_run_exceptions(
    store: WeightedCellRunExceptionStore,
    query: WeightedCellRunExceptionQuery,
) -> list[WeightedCellRunException]:
    return query.apply(store.list())


class WeightedCellRunExceptionStep(Protocol):
    """One step of the weighted cell run exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCellRunException, value: float) -> float: ...


@dataclass
class RoundingWeightedCellRunExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCellRunException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedCellRunExceptionMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: WeightedCellRunException, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentWeightedCellRunExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedCellRunException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedCellRunExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedCellRunException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedCellRunExceptionEngine:
    """Runs the weighted cell run exception steps in order and keeps a trace of each."""

    steps: list[WeightedCellRunExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedCellRunException) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedCellRunException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_cell_run_exception_engine() -> WeightedCellRunExceptionEngine:
    return WeightedCellRunExceptionEngine(
        steps=[RoundingWeightedCellRunExceptionAdjuster(step=1.0), WeightedCellRunExceptionMaximumOffsetAdjuster(weight=0.9), PercentWeightedCellRunExceptionAdjuster(percent=-15.2), MinimumWeightedCellRunExceptionAdjuster(minimum=4.2)],
        trace=[],
        floor=4.6,
        ceiling=7771.7,
    )


@dataclass
class WeightedCellRunExceptionView:
    """How screens and exports show a weighted cell run exception."""

    code_text: str
    title_text: str
    country: str
    sequence: str
    column: str
    dataset_id: str
    maximum_text: str
    null_ratio_text: str
    status_label: str


def to_weighted_cell_run_exception_view(item: WeightedCellRunException) -> WeightedCellRunExceptionView:
    return WeightedCellRunExceptionView(
        code_text=item.code,
        title_text=truncate(item.title, 64),
        country=item.country,
        sequence=str(item.sequence),
        column=item.column,
        dataset_id=item.dataset_id,
        maximum_text=format(item.maximum, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cell_run_exception_views(
    items: list[WeightedCellRunException],
) -> list[WeightedCellRunExceptionView]:
    views: list[WeightedCellRunExceptionView] = []
    for item in items:
        views.append(to_weighted_cell_run_exception_view(item))
    return views


def sum_weighted_cell_run_exception_view(view: WeightedCellRunExceptionView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_maximum = float(view.maximum_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_sequence) + parsed_maximum + parsed_null_ratio


@dataclass
class WeightedCellRunExceptionManager:
    """Moves weighted cell run exceptions through their life cycle and keeps a journal of what it did."""

    store: WeightedCellRunExceptionStore
    validator: WeightedCellRunExceptionValidator
    clock: Clock
    journal: list[str]
    engine: WeightedCellRunExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cell run exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCellRunExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cell run exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCellRunExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cell run exception {code} not found")
        result = self.engine.compute(item)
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


def new_weighted_cell_run_exception_manager(
    store: WeightedCellRunExceptionStore,
    clock: Clock,
) -> WeightedCellRunExceptionManager:
    return WeightedCellRunExceptionManager(
        store=store,
        validator=default_weighted_cell_run_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_cell_run_exception_engine(),
    )


def classify_weighted_cell_run_exception(score: float) -> str:
    """Names the band a weighted cell run exception score falls in."""
    if score < 38.2:
        return "elevated"
    if score < 40.6:
        return "low"
    return "minimal"


def weighted_cell_run_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19492.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19492.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_cell_run_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cell-run-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_cell_run_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_schedule_drafts_for_exception(items: list[GlobalScheduleDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_weighted_cell_run_exceptions_from_draft(
    items: list[GlobalScheduleDraft],
) -> list[WeightedCellRunException]:
    out: list[WeightedCellRunException] = []
    for item in items:
        derived = new_weighted_cell_run_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_weighted_cell_run_exception(item: WeightedCellRunException) -> str:
    return normalize_rolling_schedule_variance_code(item.code)


def summarize_default_notebook_bundles_for_exception(items: list[DefaultNotebookBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_weighted_cell_run_exceptions_from_bundle(
    items: list[DefaultNotebookBundle],
) -> list[WeightedCellRunException]:
    out: list[WeightedCellRunException] = []
    for item in items:
        derived = new_weighted_cell_run_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_weighted_cell_run_exception(item: WeightedCellRunException) -> str:
    return classify_default_notebook_bundle(item.weighted_total())
