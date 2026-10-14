"""Metric assignments: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.snapshot.capped_analysis_audit import capped_analysis_audit_weight
from acme_data.domains.experimentation.analysis.snapshot.tiered_analysis_assignment import TieredAnalysisAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class MetricAssignmentStatus(StrEnum):
    """Where a metric assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MetricAssignment:
    """A metric assignment as the metric team keeps it."""

    code: str
    name: str
    ratio: float
    threshold: float
    column: str
    bytes_scanned: int
    job_id: str
    locale: str
    label: str
    created_at: int
    row_count: int
    status: MetricAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MetricAssignmentStatus) -> bool:
        match self.status:
            case MetricAssignmentStatus.CREATED:
                return next_ == MetricAssignmentStatus.PUBLISHED or next_ == MetricAssignmentStatus.RETIRED
            case MetricAssignmentStatus.VALIDATED:
                match next_:
                    case MetricAssignmentStatus.RETIRED:
                        return True
                return False
            case MetricAssignmentStatus.PUBLISHED:
                match next_:
                    case MetricAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(float(self.bytes_scanned) + self.threshold, 2)

    def copy(self) -> MetricAssignment:
        return MetricAssignment(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            threshold=self.threshold,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            job_id=self.job_id,
            locale=self.locale,
            label=self.label,
            created_at=self.created_at,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_metric_assignment(code: str, name: str) -> MetricAssignment:
    """Starts a metric assignment in status created."""
    return MetricAssignment(
        code=code,
        name=name,
        ratio=0.0,
        threshold=0.0,
        column="",
        bytes_scanned=0,
        job_id="",
        locale="",
        label="",
        created_at=0,
        row_count=0,
        status=MetricAssignmentStatus.CREATED,
    )


class MetricAssignmentRule(Protocol):
    """A rule a metric assignment must pass. Check returns its problems, or none."""

    def check(self, item: MetricAssignment) -> list[str]: ...


@dataclass
class MetricAssignmentRequiredNameRule:
    message: str

    def check(self, item: MetricAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: MetricAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricAssignmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: MetricAssignment) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricAssignmentRequiredColumnRule:
    message: str

    def check(self, item: MetricAssignment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricAssignmentValidator:
    """Runs every rule of a metric assignment."""

    rules: list[MetricAssignmentRule]

    def validate(self, item: MetricAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_assignment_validator() -> MetricAssignmentValidator:
    return MetricAssignmentValidator(
        rules=[MetricAssignmentRequiredNameRule(message="metric assignment needs this field"), MetricAssignmentCodePrefixRule(prefix="OPS"), MetricAssignmentThresholdRangeRule(min=4.7, max=4151.0), MetricAssignmentRequiredColumnRule(message="metric assignment needs this field")],
    )


class MetricAssignmentStore(Protocol):
    """Keeps metric assignments by code."""

    def find(self, code: str) -> MetricAssignment | None: ...

    def save(self, item: MetricAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricAssignment]: ...


@dataclass
class MemoryMetricAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricAssignment]
    order: list[str]

    def find(self, code: str) -> MetricAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricAssignment) -> None:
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

    def list(self) -> list[MetricAssignment]:
        out: list[MetricAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_assignment_store() -> MetricAssignmentStore:
    return MemoryMetricAssignmentStore(items={}, order=[])


@dataclass
class CachedMetricAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricAssignmentStore
    entries: dict[str, MetricAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricAssignment]:
        return self.inner.list()


def new_cached_metric_assignment_store(
    inner: MemoryMetricAssignmentStore,
    ttl: int,
    clock: Clock,
) -> MetricAssignmentStore:
    return CachedMetricAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricAssignmentQuery:
    """Selects metric assignments. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricAssignment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricAssignment]) -> list[MetricAssignment]:
        matched: list[MetricAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_assignments(store: MetricAssignmentStore, query: MetricAssignmentQuery) -> list[MetricAssignment]:
    return query.apply(store.list())


@dataclass
class MetricAssignmentManager:
    """Moves metric assignments through their life cycle and keeps a journal of what it did."""

    store: MetricAssignmentStore
    validator: MetricAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_metric_assignment_manager(store: MetricAssignmentStore, clock: Clock) -> MetricAssignmentManager:
    return MetricAssignmentManager(
        store=store,
        validator=default_metric_assignment_validator(),
        clock=clock,
        journal=[],
    )


def metric_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def metric_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_tiered_analysis_assignments_for_assignment(items: list[TieredAnalysisAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_metric_assignments_from_assignment(items: list[TieredAnalysisAssignment]) -> list[MetricAssignment]:
    out: list[MetricAssignment] = []
    for item in items:
        derived = new_metric_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_metric_assignment(item: MetricAssignment) -> float:
    return capped_analysis_audit_weight(2, True)
