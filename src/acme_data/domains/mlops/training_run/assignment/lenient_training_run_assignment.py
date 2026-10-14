"""Lenient training run assignments: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_request.global_feature_view_ledger import GlobalFeatureViewLedger
from acme_data.domains.mlops.feature_view.view_request.regional_feature_view_entry import (
    classify_regional_feature_view_entry,
)
from acme_data.domains.mlops.rollback.milestone.manual_rollback_threshold import classify_manual_rollback_threshold
from acme_data.domains.mlops.rollback.milestone.regional_rollback_milestone import RegionalRollbackMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientTrainingRunAssignmentStatus(StrEnum):
    """Where a lenient training run assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientTrainingRunAssignment:
    """One lenient training run assignment, with what the planners need to act on it."""

    code: str
    title: str
    updated_at: int
    priority: int
    minimum: float
    timezone: str
    weight: float
    ends_at: int
    archived: bool
    drift: float
    status: LenientTrainingRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTrainingRunAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientTrainingRunAssignmentStatus) -> bool:
        match self.status:
            case LenientTrainingRunAssignmentStatus.OPEN:
                match next_:
                    case LenientTrainingRunAssignmentStatus.REOPENED | LenientTrainingRunAssignmentStatus.ARCHIVED:
                        return True
                return False
            case LenientTrainingRunAssignmentStatus.IN_REVIEW:
                return next_ == LenientTrainingRunAssignmentStatus.REOPENED
            case LenientTrainingRunAssignmentStatus.RESOLVED:
                match next_:
                    case LenientTrainingRunAssignmentStatus.REOPENED:
                        return True
                return False
            case LenientTrainingRunAssignmentStatus.REOPENED:
                match next_:
                    case LenientTrainingRunAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTrainingRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient training run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) * float(self.updated_at), 2)

    def copy(self) -> LenientTrainingRunAssignment:
        return LenientTrainingRunAssignment(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            priority=self.priority,
            minimum=self.minimum,
            timezone=self.timezone,
            weight=self.weight,
            ends_at=self.ends_at,
            archived=self.archived,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_training_run_assignment(code: str, title: str) -> LenientTrainingRunAssignment:
    """Starts a lenient training run assignment in status open."""
    return LenientTrainingRunAssignment(
        code=code,
        title=title,
        updated_at=0,
        priority=0,
        minimum=0.0,
        timezone="",
        weight=0.0,
        ends_at=0,
        archived=False,
        drift=0.0,
        status=LenientTrainingRunAssignmentStatus.OPEN,
    )


class LenientTrainingRunAssignmentRule(Protocol):
    """A rule a lenient training run assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientTrainingRunAssignment) -> list[str]: ...


@dataclass
class LenientTrainingRunAssignmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientTrainingRunAssignment) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientTrainingRunAssignmentRequiredTitleRule:
    message: str

    def check(self, item: LenientTrainingRunAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTrainingRunAssignmentTimezoneLengthRule:
    max_length: int

    def check(self, item: LenientTrainingRunAssignment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTrainingRunAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientTrainingRunAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTrainingRunAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientTrainingRunAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class LenientTrainingRunAssignmentRequiredTimezoneRule:
    message: str

    def check(self, item: LenientTrainingRunAssignment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTrainingRunAssignmentValidator:
    """Runs every rule of a lenient training run assignment."""

    rules: list[LenientTrainingRunAssignmentRule]

    def validate(self, item: LenientTrainingRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTrainingRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTrainingRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_training_run_assignment_validator() -> LenientTrainingRunAssignmentValidator:
    return LenientTrainingRunAssignmentValidator(
        rules=[LenientTrainingRunAssignmentUpdatedAtRangeRule(min=32, max=120), LenientTrainingRunAssignmentRequiredTitleRule(message="lenient training run assignment needs a value"), LenientTrainingRunAssignmentTimezoneLengthRule(max_length=80), LenientTrainingRunAssignmentCodePrefixRule(prefix="Q"), LenientTrainingRunAssignmentAllowedTitleRule(allowed=[]), LenientTrainingRunAssignmentRequiredTimezoneRule(message="lenient training run assignment needs an entry")],
    )


class LenientTrainingRunAssignmentStore(Protocol):
    """Keeps lenient training run assignments by code."""

    def find(self, code: str) -> LenientTrainingRunAssignment | None: ...

    def save(self, item: LenientTrainingRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTrainingRunAssignment]: ...


@dataclass
class MemoryLenientTrainingRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTrainingRunAssignment]
    order: list[str]

    def find(self, code: str) -> LenientTrainingRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTrainingRunAssignment) -> None:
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

    def list(self) -> list[LenientTrainingRunAssignment]:
        out: list[LenientTrainingRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_training_run_assignment_store() -> LenientTrainingRunAssignmentStore:
    return MemoryLenientTrainingRunAssignmentStore(items={}, order=[])


@dataclass
class CachedLenientTrainingRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTrainingRunAssignmentStore
    entries: dict[str, LenientTrainingRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTrainingRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTrainingRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTrainingRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTrainingRunAssignment]:
        return self.inner.list()


def new_cached_lenient_training_run_assignment_store(
    inner: MemoryLenientTrainingRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LenientTrainingRunAssignmentStore:
    return CachedLenientTrainingRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTrainingRunAssignmentQuery:
    """Selects lenient training run assignments. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTrainingRunAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTrainingRunAssignment]) -> list[LenientTrainingRunAssignment]:
        matched: list[LenientTrainingRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_training_run_assignments(
    store: LenientTrainingRunAssignmentStore,
    query: LenientTrainingRunAssignmentQuery,
) -> list[LenientTrainingRunAssignment]:
    return query.apply(store.list())


@dataclass
class LenientTrainingRunAssignmentView:
    """How screens and exports show a lenient training run assignment."""

    code: str
    title: str
    updated_at_text: str
    priority_text: str
    minimum: str
    timezone: str
    weight_text: str
    ends_at_text: str
    archived_text: str
    drift_text: str
    status_label: str


def to_lenient_training_run_assignment_view(item: LenientTrainingRunAssignment) -> LenientTrainingRunAssignmentView:
    return LenientTrainingRunAssignmentView(
        code=item.code,
        title=truncate(item.title, 64),
        updated_at_text=str(item.updated_at),
        priority_text=str(item.priority),
        minimum=format(item.minimum, ".2f"),
        timezone=item.timezone,
        weight_text=format(item.weight, ".2f"),
        ends_at_text=str(item.ends_at),
        archived_text=f"{item.archived}",
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_training_run_assignment_views(
    items: list[LenientTrainingRunAssignment],
) -> list[LenientTrainingRunAssignmentView]:
    views: list[LenientTrainingRunAssignmentView] = []
    for item in items:
        views.append(to_lenient_training_run_assignment_view(item))
    return views


def sum_lenient_training_run_assignment_view(view: LenientTrainingRunAssignmentView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_priority = int(view.priority_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_updated_at) + float(parsed_priority) + parsed_minimum


@dataclass
class LenientTrainingRunAssignmentCoordinator:
    """Moves lenient training run assignments through their life cycle and keeps a journal of what it did."""

    store: LenientTrainingRunAssignmentStore
    validator: LenientTrainingRunAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient training run assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientTrainingRunAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient training run assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientTrainingRunAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_lenient_training_run_assignment_coordinator(
    store: LenientTrainingRunAssignmentStore,
    clock: Clock,
) -> LenientTrainingRunAssignmentCoordinator:
    return LenientTrainingRunAssignmentCoordinator(
        store=store,
        validator=default_lenient_training_run_assignment_validator(),
        clock=clock,
        journal=[],
    )


def lenient_training_run_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_lenient_training_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-training-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_training_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23805.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23805.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_training_run_assignment(score: float) -> str:
    """Names the band a lenient training run assignment score falls in."""
    if score < 21.0:
        return "critical"
    if score < 90.3:
        return "minimal"
    return "watch"


def summarize_regional_rollback_milestones_for_assignment(
    items: list[RegionalRollbackMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_training_run_assignments_from_milestone(
    items: list[RegionalRollbackMilestone],
) -> list[LenientTrainingRunAssignment]:
    out: list[LenientTrainingRunAssignment] = []
    for item in items:
        derived = new_lenient_training_run_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_lenient_training_run_assignment(item: LenientTrainingRunAssignment) -> str:
    return classify_manual_rollback_threshold(item.weighted_total())


def summarize_global_feature_view_ledgers_for_assignment(items: list[GlobalFeatureViewLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_lenient_training_run_assignments_from_ledger(
    items: list[GlobalFeatureViewLedger],
) -> list[LenientTrainingRunAssignment]:
    out: list[LenientTrainingRunAssignment] = []
    for item in items:
        derived = new_lenient_training_run_assignment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_lenient_training_run_assignment(item: LenientTrainingRunAssignment) -> str:
    return classify_regional_feature_view_entry(item.weighted_total())
