"""Fallback parameter checkpoints: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.schedule.weighted_cell_run_summary import (
    WeightedCellRunSummary,
    normalize_weighted_cell_run_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackParameterCheckpointStatus(StrEnum):
    """Where a fallback parameter checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackParameterCheckpoint:
    """A fallback parameter checkpoint as the parameter team keeps it."""

    code: str
    label: str
    created_at: int
    minimum: float
    maximum: float
    sample_rate: float
    grace_days: int
    owner_id: str
    locale: str
    status: FallbackParameterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterCheckpointStatus) -> bool:
        match self.status:
            case FallbackParameterCheckpointStatus.NEW:
                match next_:
                    case FallbackParameterCheckpointStatus.RUNNING | FallbackParameterCheckpointStatus.FAILED:
                        return True
                return False
            case FallbackParameterCheckpointStatus.QUEUED:
                match next_:
                    case FallbackParameterCheckpointStatus.RUNNING | FallbackParameterCheckpointStatus.FAILED:
                        return True
                return False
            case FallbackParameterCheckpointStatus.RUNNING:
                match next_:
                    case FallbackParameterCheckpointStatus.DONE | FallbackParameterCheckpointStatus.FAILED:
                        return True
                return False
            case FallbackParameterCheckpointStatus.DONE:
                return next_ == FallbackParameterCheckpointStatus.FAILED
        return False

    def move_to(self, next_: FallbackParameterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.created_at) * self.minimum, 2)

    def copy(self) -> FallbackParameterCheckpoint:
        return FallbackParameterCheckpoint(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            minimum=self.minimum,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            grace_days=self.grace_days,
            owner_id=self.owner_id,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_parameter_checkpoint(code: str, label: str) -> FallbackParameterCheckpoint:
    """Starts a fallback parameter checkpoint in status new."""
    return FallbackParameterCheckpoint(
        code=code,
        label=label,
        created_at=0,
        minimum=0.0,
        maximum=0.0,
        sample_rate=0.0,
        grace_days=0,
        owner_id="",
        locale="",
        status=FallbackParameterCheckpointStatus.NEW,
    )


class FallbackParameterCheckpointRule(Protocol):
    """A rule a fallback parameter checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: FallbackParameterCheckpoint) -> list[str]: ...


@dataclass
class FallbackParameterCheckpointSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackParameterCheckpoint) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackParameterCheckpointRequiredOwnerIdRule:
    message: str

    def check(self, item: FallbackParameterCheckpoint) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackParameterCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: FallbackParameterCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackParameterCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class FallbackParameterCheckpointValidator:
    """Runs every rule of a fallback parameter checkpoint."""

    rules: list[FallbackParameterCheckpointRule]

    def validate(self, item: FallbackParameterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackParameterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackParameterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_parameter_checkpoint_validator() -> FallbackParameterCheckpointValidator:
    return FallbackParameterCheckpointValidator(
        rules=[FallbackParameterCheckpointSampleRateRangeRule(min=8.9, max=2115.8), FallbackParameterCheckpointRequiredOwnerIdRule(message="fallback parameter checkpoint needs an entry"), FallbackParameterCheckpointLabelLengthRule(max_length=3600), FallbackParameterCheckpointAllowedCodeRule(allowed=["adaptive", "lenient"])],
    )


class FallbackParameterCheckpointStore(Protocol):
    """Keeps fallback parameter checkpoints by code."""

    def find(self, code: str) -> FallbackParameterCheckpoint | None: ...

    def save(self, item: FallbackParameterCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackParameterCheckpoint]: ...


@dataclass
class MemoryFallbackParameterCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackParameterCheckpoint]
    order: list[str]

    def find(self, code: str) -> FallbackParameterCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackParameterCheckpoint) -> None:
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

    def list(self) -> list[FallbackParameterCheckpoint]:
        out: list[FallbackParameterCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_parameter_checkpoint_store() -> FallbackParameterCheckpointStore:
    return MemoryFallbackParameterCheckpointStore(items={}, order=[])


@dataclass
class CachedFallbackParameterCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackParameterCheckpointStore
    entries: dict[str, FallbackParameterCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackParameterCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackParameterCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackParameterCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackParameterCheckpoint]:
        return self.inner.list()


def new_cached_fallback_parameter_checkpoint_store(
    inner: MemoryFallbackParameterCheckpointStore,
    ttl: int,
    clock: Clock,
) -> FallbackParameterCheckpointStore:
    return CachedFallbackParameterCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackParameterCheckpointQuery:
    """Selects fallback parameter checkpoints. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackParameterCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackParameterCheckpoint]) -> list[FallbackParameterCheckpoint]:
        matched: list[FallbackParameterCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_parameter_checkpoints(
    store: FallbackParameterCheckpointStore,
    query: FallbackParameterCheckpointQuery,
) -> list[FallbackParameterCheckpoint]:
    return query.apply(store.list())


@dataclass
class FallbackParameterCheckpointReport:
    """Totals of fallback parameter checkpoints by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_fallback_parameter_checkpoint_report(
    title: str,
    items: list[FallbackParameterCheckpoint],
    clock: Clock,
) -> FallbackParameterCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackParameterCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackParameterCheckpointWorkflow:
    """Moves fallback parameter checkpoints through their life cycle and keeps a journal of what it did."""

    store: FallbackParameterCheckpointStore
    validator: FallbackParameterCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackParameterCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackParameterCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_fallback_parameter_checkpoint_workflow(
    store: FallbackParameterCheckpointStore,
    clock: Clock,
) -> FallbackParameterCheckpointWorkflow:
    return FallbackParameterCheckpointWorkflow(
        store=store,
        validator=default_fallback_parameter_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def fallback_parameter_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def fallback_parameter_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28996.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28996.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_cell_run_summaries_for_checkpoint(items: list[WeightedCellRunSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_parameter_checkpoints_from_summary(
    items: list[WeightedCellRunSummary],
) -> list[FallbackParameterCheckpoint]:
    out: list[FallbackParameterCheckpoint] = []
    for item in items:
        derived = new_fallback_parameter_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_fallback_parameter_checkpoint(item: FallbackParameterCheckpoint) -> str:
    return normalize_weighted_cell_run_summary_code(item.code)
