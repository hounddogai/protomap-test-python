"""Export batches: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ExportBatchStatus(StrEnum):
    """Where a export batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExportBatch:
    """The record of a export batch and its current status."""

    code: str
    label: str
    window_days: int
    floor_value: float
    updated_at: int
    currency: str
    weight: float
    status: ExportBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExportBatchStatus) -> bool:
        match self.status:
            case ExportBatchStatus.NEW:
                return next_ == ExportBatchStatus.FAILED
            case ExportBatchStatus.QUEUED:
                match next_:
                    case ExportBatchStatus.RUNNING | ExportBatchStatus.FAILED:
                        return True
                return False
            case ExportBatchStatus.RUNNING:
                return next_ == ExportBatchStatus.DONE or next_ == ExportBatchStatus.FAILED
            case ExportBatchStatus.DONE:
                return next_ == ExportBatchStatus.FAILED
        return False

    def move_to(self, next_: ExportBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(float(self.updated_at) - float(self.window_days), 2)

    def copy(self) -> ExportBatch:
        return ExportBatch(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            floor_value=self.floor_value,
            updated_at=self.updated_at,
            currency=self.currency,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_batch(code: str, label: str) -> ExportBatch:
    """Starts a export batch in status new."""
    return ExportBatch(
        code=code,
        label=label,
        window_days=0,
        floor_value=0.0,
        updated_at=0,
        currency="",
        weight=0.0,
        status=ExportBatchStatus.NEW,
    )


class ExportBatchRule(Protocol):
    """A rule a export batch must pass. Check returns its problems, or none."""

    def check(self, item: ExportBatch) -> list[str]: ...


@dataclass
class ExportBatchCodePrefixRule:
    prefix: str

    def check(self, item: ExportBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportBatchRequiredLabelRule:
    message: str

    def check(self, item: ExportBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportBatchCurrencyLengthRule:
    max_length: int

    def check(self, item: ExportBatch) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportBatchCodeLengthRule:
    max_length: int

    def check(self, item: ExportBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportBatchValidator:
    """Runs every rule of a export batch."""

    rules: list[ExportBatchRule]

    def validate(self, item: ExportBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_batch_validator() -> ExportBatchValidator:
    return ExportBatchValidator(
        rules=[ExportBatchCodePrefixRule(prefix="X"), ExportBatchRequiredLabelRule(message="export batch needs this field"), ExportBatchCurrencyLengthRule(max_length=3600), ExportBatchCodeLengthRule(max_length=120)],
    )


class ExportBatchStore(Protocol):
    """Keeps export batches by code."""

    def find(self, code: str) -> ExportBatch | None: ...

    def save(self, item: ExportBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportBatch]: ...


@dataclass
class MemoryExportBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportBatch]
    order: list[str]

    def find(self, code: str) -> ExportBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportBatch) -> None:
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

    def list(self) -> list[ExportBatch]:
        out: list[ExportBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_batch_store() -> ExportBatchStore:
    return MemoryExportBatchStore(items={}, order=[])


@dataclass
class CachedExportBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportBatchStore
    entries: dict[str, ExportBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportBatch]:
        return self.inner.list()


def new_cached_export_batch_store(inner: MemoryExportBatchStore, ttl: int, clock: Clock) -> ExportBatchStore:
    return CachedExportBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportBatchQuery:
    """Selects export batches. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportBatch]) -> list[ExportBatch]:
        matched: list[ExportBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_batches(store: ExportBatchStore, query: ExportBatchQuery) -> list[ExportBatch]:
    return query.apply(store.list())


class ExportBatchStep(Protocol):
    """One step of the export batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportBatch, value: float) -> float: ...


@dataclass
class RoundingExportBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExportBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExportBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExportBatchEngine:
    """Runs the export batch steps in order and keeps a trace of each."""

    steps: list[ExportBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExportBatch) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ExportBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_export_batch_engine(flags: Registry) -> ExportBatchEngine:
    return ExportBatchEngine(
        steps=[RoundingExportBatchAdjuster(step=0.25), FlaggedExportBatchAdjuster(flags=flags, flag="export-batch-legacy", percent=-7.9), TieredExportBatchAdjuster(bounds=[8527.0, 9031.0], rates=[0.91, 0.9])],
        trace=[],
        floor=2.9,
        ceiling=60622.1,
    )


@dataclass
class ExportBatchView:
    """How screens and exports show a export batch."""

    code: str
    label: str
    window_days: str
    floor_value: str
    updated_at_text: str
    currency: str
    weight_text: str
    status_label: str


def to_export_batch_view(item: ExportBatch) -> ExportBatchView:
    return ExportBatchView(
        code=item.code,
        label=truncate(item.label, 64),
        window_days=str(item.window_days),
        floor_value=format(item.floor_value, ".2f"),
        updated_at_text=str(item.updated_at),
        currency=item.currency,
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_batch_views(items: list[ExportBatch]) -> list[ExportBatchView]:
    views: list[ExportBatchView] = []
    for item in items:
        views.append(to_export_batch_view(item))
    return views


def sum_export_batch_view(view: ExportBatchView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_floor_value = float(view.floor_value)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_window_days) + parsed_floor_value + float(parsed_updated_at)


@dataclass
class ExportBatchDesk:
    """Moves export batches through their life cycle and keeps a journal of what it did."""

    store: ExportBatchStore
    validator: ExportBatchValidator
    clock: Clock
    journal: list[str]
    engine: ExportBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export batch {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_export_batch_desk(store: ExportBatchStore, clock: Clock, flags: Registry) -> ExportBatchDesk:
    return ExportBatchDesk(
        store=store,
        validator=default_export_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_export_batch_engine(flags),
    )


def merge_export_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
