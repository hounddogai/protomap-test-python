"""Manual export rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.milestone.fallback_parameter_summary import (
    FallbackParameterSummary,
    fallback_parameter_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualExportRollupStatus(StrEnum):
    """Where a manual export rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualExportRollup:
    """The record of a manual export rollup and its current status."""

    code: str
    name: str
    quantity: int
    ratio: float
    tags: list[str]
    duration_minutes: int
    sequence: int
    partition: str
    label: str
    score: float
    status: ManualExportRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExportRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualExportRollupStatus) -> bool:
        match self.status:
            case ManualExportRollupStatus.CREATED:
                return next_ == ManualExportRollupStatus.VALIDATED
            case ManualExportRollupStatus.VALIDATED:
                match next_:
                    case ManualExportRollupStatus.PUBLISHED | ManualExportRollupStatus.RETIRED:
                        return True
                return False
            case ManualExportRollupStatus.PUBLISHED:
                match next_:
                    case ManualExportRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExportRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual export rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.quantity) * float(self.duration_minutes), 2)

    def copy(self) -> ManualExportRollup:
        return ManualExportRollup(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            ratio=self.ratio,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            partition=self.partition,
            label=self.label,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_export_rollup(code: str, name: str) -> ManualExportRollup:
    """Starts a manual export rollup in status created."""
    return ManualExportRollup(
        code=code,
        name=name,
        quantity=0,
        ratio=0.0,
        tags=[],
        duration_minutes=0,
        sequence=0,
        partition="",
        label="",
        score=0.0,
        status=ManualExportRollupStatus.CREATED,
    )


class ManualExportRollupRule(Protocol):
    """A rule a manual export rollup must pass. Check returns its problems, or none."""

    def check(self, item: ManualExportRollup) -> list[str]: ...


@dataclass
class ManualExportRollupSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ManualExportRollup) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ManualExportRollupRequiredNameRule:
    message: str

    def check(self, item: ManualExportRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExportRollupPartitionLengthRule:
    max_length: int

    def check(self, item: ManualExportRollup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExportRollupNameLengthRule:
    max_length: int

    def check(self, item: ManualExportRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExportRollupRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualExportRollup) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualExportRollupLabelLengthRule:
    max_length: int

    def check(self, item: ManualExportRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExportRollupValidator:
    """Runs every rule of a manual export rollup."""

    rules: list[ManualExportRollupRule]

    def validate(self, item: ManualExportRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualExportRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExportRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_export_rollup_validator() -> ManualExportRollupValidator:
    return ManualExportRollupValidator(
        rules=[ManualExportRollupSequenceRangeRule(min=32, max=3600), ManualExportRollupRequiredNameRule(message="manual export rollup needs this field"), ManualExportRollupPartitionLengthRule(max_length=32), ManualExportRollupNameLengthRule(max_length=16), ManualExportRollupRatioRangeRule(min=3.7, max=2806.6), ManualExportRollupLabelLengthRule(max_length=80)],
    )


class ManualExportRollupStore(Protocol):
    """Keeps manual export rollups by code."""

    def find(self, code: str) -> ManualExportRollup | None: ...

    def save(self, item: ManualExportRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExportRollup]: ...


@dataclass
class MemoryManualExportRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExportRollup]
    order: list[str]

    def find(self, code: str) -> ManualExportRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExportRollup) -> None:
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

    def list(self) -> list[ManualExportRollup]:
        out: list[ManualExportRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_export_rollup_store() -> ManualExportRollupStore:
    return MemoryManualExportRollupStore(items={}, order=[])


@dataclass
class CachedManualExportRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExportRollupStore
    entries: dict[str, ManualExportRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExportRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExportRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExportRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExportRollup]:
        return self.inner.list()


def new_cached_manual_export_rollup_store(
    inner: MemoryManualExportRollupStore,
    ttl: int,
    clock: Clock,
) -> ManualExportRollupStore:
    return CachedManualExportRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExportRollupQuery:
    """Selects manual export rollups. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExportRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExportRollup]) -> list[ManualExportRollup]:
        matched: list[ManualExportRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_export_rollups(
    store: ManualExportRollupStore,
    query: ManualExportRollupQuery,
) -> list[ManualExportRollup]:
    return query.apply(store.list())


class ManualExportRollupModifier(Protocol):
    """One step of the manual export rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExportRollup, value: float) -> float: ...


@dataclass
class CapManualExportRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualExportRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualExportRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExportRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualExportRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualExportRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualExportRollupEngine:
    """Runs the manual export rollup steps in order and keeps a trace of each."""

    steps: list[ManualExportRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualExportRollup) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ManualExportRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_export_rollup_engine() -> ManualExportRollupEngine:
    return ManualExportRollupEngine(
        steps=[CapManualExportRollupAdjuster(cap=10155.0), PercentManualExportRollupAdjuster(percent=6.9), RoundingManualExportRollupAdjuster(step=0.1)],
        trace=[],
        floor=3.8,
        ceiling=38202.0,
    )


@dataclass
class ManualExportRollupView:
    """How screens and exports show a manual export rollup."""

    code: str
    name: str
    quantity_text: str
    ratio: str
    duration_minutes_text: str
    sequence_text: str
    partition: str
    label: str
    score: str
    status_label: str


def to_manual_export_rollup_view(item: ManualExportRollup) -> ManualExportRollupView:
    return ManualExportRollupView(
        code=item.code,
        name=truncate(item.name, 80),
        quantity_text=str(item.quantity),
        ratio=format(item.ratio, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        sequence_text=str(item.sequence),
        partition=truncate(item.partition, 80),
        label=item.label,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_export_rollup_views(items: list[ManualExportRollup]) -> list[ManualExportRollupView]:
    views: list[ManualExportRollupView] = []
    for item in items:
        views.append(to_manual_export_rollup_view(item))
    return views


def sum_manual_export_rollup_view(view: ManualExportRollupView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_ratio = float(view.ratio)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_quantity) + parsed_ratio + float(parsed_duration_minutes)


@dataclass
class ManualExportRollupCoordinator:
    """Moves manual export rollups through their life cycle and keeps a journal of what it did."""

    store: ManualExportRollupStore
    validator: ManualExportRollupValidator
    clock: Clock
    journal: list[str]
    engine: ManualExportRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExportRollupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExportRollupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export rollup {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_manual_export_rollup_coordinator(
    store: ManualExportRollupStore,
    clock: Clock,
) -> ManualExportRollupCoordinator:
    return ManualExportRollupCoordinator(
        store=store,
        validator=default_manual_export_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_export_rollup_engine(),
    )


def manual_export_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def manual_export_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38809.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38809.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_parameter_summaries_for_rollup(items: list[FallbackParameterSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_manual_export_rollups_from_summary(items: list[FallbackParameterSummary]) -> list[ManualExportRollup]:
    out: list[ManualExportRollup] = []
    for item in items:
        derived = new_manual_export_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_manual_export_rollup(item: ManualExportRollup) -> str:
    return fallback_parameter_summary_bucket(item.adjusted_volume())
