"""Training run mappings: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunMappingStatus(StrEnum):
    """Where a training run mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunMapping:
    """The record of a training run mapping and its current status."""

    code: str
    title: str
    grace_days: int
    weight: float
    expires_at: int
    cost: float
    rate: float
    window_days: int
    category: str
    quantity: int
    threshold: float
    status: TrainingRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunMappingStatus) -> bool:
        match self.status:
            case TrainingRunMappingStatus.IDLE:
                match next_:
                    case TrainingRunMappingStatus.WARMING:
                        return True
                return False
            case TrainingRunMappingStatus.WARMING:
                return next_ == TrainingRunMappingStatus.READY or next_ == TrainingRunMappingStatus.DRAINING
            case TrainingRunMappingStatus.READY:
                return next_ == TrainingRunMappingStatus.DRAINING or next_ == TrainingRunMappingStatus.STOPPED
            case TrainingRunMappingStatus.DRAINING:
                match next_:
                    case TrainingRunMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.grace_days) * self.weight, 2)

    def copy(self) -> TrainingRunMapping:
        return TrainingRunMapping(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            weight=self.weight,
            expires_at=self.expires_at,
            cost=self.cost,
            rate=self.rate,
            window_days=self.window_days,
            category=self.category,
            quantity=self.quantity,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_training_run_mapping(code: str, title: str) -> TrainingRunMapping:
    """Starts a training run mapping in status idle."""
    return TrainingRunMapping(
        code=code,
        title=title,
        grace_days=0,
        weight=0.0,
        expires_at=0,
        cost=0.0,
        rate=0.0,
        window_days=0,
        category="",
        quantity=0,
        threshold=0.0,
        status=TrainingRunMappingStatus.IDLE,
    )


class TrainingRunMappingRule(Protocol):
    """A rule a training run mapping must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunMapping) -> list[str]: ...


@dataclass
class TrainingRunMappingCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunMappingTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunMappingRequiredTitleRule:
    message: str

    def check(self, item: TrainingRunMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunMappingValidator:
    """Runs every rule of a training run mapping."""

    rules: list[TrainingRunMappingRule]

    def validate(self, item: TrainingRunMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_mapping_validator() -> TrainingRunMappingValidator:
    return TrainingRunMappingValidator(
        rules=[TrainingRunMappingCodeLengthRule(max_length=255), TrainingRunMappingTitleLengthRule(max_length=255), TrainingRunMappingRequiredTitleRule(message="training run mapping needs this field")],
    )


class TrainingRunMappingStore(Protocol):
    """Keeps training run mappings by code."""

    def find(self, code: str) -> TrainingRunMapping | None: ...

    def save(self, item: TrainingRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunMapping]: ...


@dataclass
class MemoryTrainingRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunMapping]
    order: list[str]

    def find(self, code: str) -> TrainingRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunMapping) -> None:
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

    def list(self) -> list[TrainingRunMapping]:
        out: list[TrainingRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_mapping_store() -> TrainingRunMappingStore:
    return MemoryTrainingRunMappingStore(items={}, order=[])


@dataclass
class CachedTrainingRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunMappingStore
    entries: dict[str, TrainingRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunMapping]:
        return self.inner.list()


def new_cached_training_run_mapping_store(
    inner: MemoryTrainingRunMappingStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunMappingStore:
    return CachedTrainingRunMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunMappingQuery:
    """Selects training run mappings. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunMapping]) -> list[TrainingRunMapping]:
        matched: list[TrainingRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_mappings(
    store: TrainingRunMappingStore,
    query: TrainingRunMappingQuery,
) -> list[TrainingRunMapping]:
    return query.apply(store.list())


class TrainingRunMappingAdjuster(Protocol):
    """One step of the training run mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunMapping, value: float) -> float: ...


@dataclass
class TrainingRunMappingGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: TrainingRunMapping, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PercentTrainingRunMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTrainingRunMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunMappingEngine:
    """Runs the training run mapping steps in order and keeps a trace of each."""

    steps: list[TrainingRunMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunMapping) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[TrainingRunMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_mapping_engine() -> TrainingRunMappingEngine:
    return TrainingRunMappingEngine(
        steps=[TrainingRunMappingGraceDaysOffsetAdjuster(weight=0.58), PercentTrainingRunMappingAdjuster(percent=20.4), CapTrainingRunMappingAdjuster(cap=42991.0)],
        trace=[],
        floor=3.1,
        ceiling=6367.6,
    )


@dataclass
class TrainingRunMappingView:
    """How screens and exports show a training run mapping."""

    code: str
    title: str
    grace_days_text: str
    weight: str
    expires_at_text: str
    cost: str
    rate: str
    window_days_text: str
    category: str
    quantity: str
    threshold: str
    status_label: str


def to_training_run_mapping_view(item: TrainingRunMapping) -> TrainingRunMappingView:
    return TrainingRunMappingView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 64),
        grace_days_text=str(item.grace_days),
        weight=format(item.weight, ".2f"),
        expires_at_text=str(item.expires_at),
        cost=format(item.cost, ".2f"),
        rate=format(item.rate, ".2f"),
        window_days_text=str(item.window_days),
        category=item.category,
        quantity=str(item.quantity),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_mapping_views(items: list[TrainingRunMapping]) -> list[TrainingRunMappingView]:
    views: list[TrainingRunMappingView] = []
    for item in items:
        views.append(to_training_run_mapping_view(item))
    return views


def sum_training_run_mapping_view(view: TrainingRunMappingView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_weight = float(view.weight)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_grace_days) + parsed_weight + float(parsed_expires_at)


@dataclass
class TrainingRunMappingReport:
    """Totals of training run mappings by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_training_run_mapping_report(
    title: str,
    items: list[TrainingRunMapping],
    clock: Clock,
) -> TrainingRunMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_training_run_mapping_code(code: str) -> str:
    """Puts a training run mapping code in its canonical TRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRM-"):
        return clean
    return f"TRM-{clean.replace(' ', '-')}"


def training_run_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
