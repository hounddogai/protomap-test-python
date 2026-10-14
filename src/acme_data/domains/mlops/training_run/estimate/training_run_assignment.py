"""Training run assignments: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.template.global_evaluation_template import GlobalEvaluationTemplate
from acme_data.domains.mlops.evaluation.template.scheduled_evaluation_template import (
    classify_scheduled_evaluation_template,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class TrainingRunAssignmentStatus(StrEnum):
    """Where a training run assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TrainingRunAssignment:
    """A training run assignment as the training run team keeps it."""

    code: str
    name: str
    limit: int
    null_ratio: float
    country: str
    reviewer: str
    status: TrainingRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunAssignmentStatus) -> bool:
        match self.status:
            case TrainingRunAssignmentStatus.NEW:
                match next_:
                    case TrainingRunAssignmentStatus.DONE | TrainingRunAssignmentStatus.FAILED:
                        return True
                return False
            case TrainingRunAssignmentStatus.QUEUED:
                return next_ == TrainingRunAssignmentStatus.DONE
            case TrainingRunAssignmentStatus.RUNNING:
                return next_ == TrainingRunAssignmentStatus.DONE
            case TrainingRunAssignmentStatus.DONE:
                return next_ == TrainingRunAssignmentStatus.FAILED
        return False

    def move_to(self, next_: TrainingRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'training run assignment'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.limit) + self.null_ratio, 2)

    def copy(self) -> TrainingRunAssignment:
        return TrainingRunAssignment(
            code=self.code,
            name=self.name,
            limit=self.limit,
            null_ratio=self.null_ratio,
            country=self.country,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_training_run_assignment(code: str, name: str) -> TrainingRunAssignment:
    """Starts a training run assignment in status new."""
    return TrainingRunAssignment(
        code=code,
        name=name,
        limit=0,
        null_ratio=0.0,
        country="",
        reviewer="",
        status=TrainingRunAssignmentStatus.NEW,
    )


class TrainingRunAssignmentRule(Protocol):
    """A rule a training run assignment must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunAssignment) -> list[str]: ...


@dataclass
class TrainingRunAssignmentNameLengthRule:
    max_length: int

    def check(self, item: TrainingRunAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunAssignmentRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunAssignmentRequiredReviewerRule:
    message: str

    def check(self, item: TrainingRunAssignment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAssignmentCountryLengthRule:
    max_length: int

    def check(self, item: TrainingRunAssignment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunAssignmentValidator:
    """Runs every rule of a training run assignment."""

    rules: list[TrainingRunAssignmentRule]

    def validate(self, item: TrainingRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_assignment_validator() -> TrainingRunAssignmentValidator:
    return TrainingRunAssignmentValidator(
        rules=[TrainingRunAssignmentNameLengthRule(max_length=80), TrainingRunAssignmentRequiredCodeRule(message="training run assignment needs a value"), TrainingRunAssignmentCodeLengthRule(max_length=3600), TrainingRunAssignmentRequiredReviewerRule(message="training run assignment needs an entry"), TrainingRunAssignmentCountryLengthRule(max_length=80)],
    )


class TrainingRunAssignmentStore(Protocol):
    """Keeps training run assignments by code."""

    def find(self, code: str) -> TrainingRunAssignment | None: ...

    def save(self, item: TrainingRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunAssignment]: ...


@dataclass
class MemoryTrainingRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunAssignment]
    order: list[str]

    def find(self, code: str) -> TrainingRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunAssignment) -> None:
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

    def list(self) -> list[TrainingRunAssignment]:
        out: list[TrainingRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_assignment_store() -> TrainingRunAssignmentStore:
    return MemoryTrainingRunAssignmentStore(items={}, order=[])


@dataclass
class CachedTrainingRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunAssignmentStore
    entries: dict[str, TrainingRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunAssignment]:
        return self.inner.list()


def new_cached_training_run_assignment_store(
    inner: MemoryTrainingRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunAssignmentStore:
    return CachedTrainingRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunAssignmentQuery:
    """Selects training run assignments. Empty fields match all."""

    country: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunAssignment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunAssignment]) -> list[TrainingRunAssignment]:
        matched: list[TrainingRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_assignments(
    store: TrainingRunAssignmentStore,
    query: TrainingRunAssignmentQuery,
) -> list[TrainingRunAssignment]:
    return query.apply(store.list())


def training_run_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_training_run_assignment(score: float) -> str:
    """Names the band a training run assignment score falls in."""
    if score < 27.2:
        return "ok"
    if score < 64.2:
        return "watch"
    if score < 94.2:
        return "minimal"
    if score < 97.2:
        return "low"
    return "elevated"


def training_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15014.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15014.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_evaluation_templates_for_assignment(items: list[GlobalEvaluationTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_training_run_assignments_from_template(
    items: list[GlobalEvaluationTemplate],
) -> list[TrainingRunAssignment]:
    out: list[TrainingRunAssignment] = []
    for item in items:
        derived = new_training_run_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_training_run_assignment_extra(item: TrainingRunAssignment) -> str:
    return classify_scheduled_evaluation_template(item.net_load())
