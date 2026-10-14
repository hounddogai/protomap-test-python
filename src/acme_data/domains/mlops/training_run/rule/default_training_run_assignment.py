"""Default training run assignments: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.override_item.shadow_claim import ShadowClaim, shadow_claim_weight
from acme_data.domains.mlops.training_run.forecast.training_run_forecast import training_run_forecast_bucket
from acme_data.domains.mlops.training_run.forecast.training_run_request import TrainingRunRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultTrainingRunAssignmentStatus(StrEnum):
    """Where a default training run assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultTrainingRunAssignment:
    """A default training run assignment. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    revision: int
    pinned: bool
    freshness_hours: int
    status: DefaultTrainingRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTrainingRunAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultTrainingRunAssignmentStatus) -> bool:
        match self.status:
            case DefaultTrainingRunAssignmentStatus.PLANNED:
                match next_:
                    case DefaultTrainingRunAssignmentStatus.SCHEDULED | DefaultTrainingRunAssignmentStatus.COMPLETED:
                        return True
                return False
            case DefaultTrainingRunAssignmentStatus.SCHEDULED:
                return next_ == DefaultTrainingRunAssignmentStatus.CANCELLED
            case DefaultTrainingRunAssignmentStatus.IN_PROGRESS:
                return next_ == DefaultTrainingRunAssignmentStatus.COMPLETED
            case DefaultTrainingRunAssignmentStatus.COMPLETED:
                return next_ == DefaultTrainingRunAssignmentStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultTrainingRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default training run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) * float(self.revision), 2)

    def copy(self) -> DefaultTrainingRunAssignment:
        return DefaultTrainingRunAssignment(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            revision=self.revision,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_training_run_assignment(code: str, title: str) -> DefaultTrainingRunAssignment:
    """Starts a default training run assignment in status planned."""
    return DefaultTrainingRunAssignment(
        code=code,
        title=title,
        accuracy=0.0,
        revision=0,
        pinned=False,
        freshness_hours=0,
        status=DefaultTrainingRunAssignmentStatus.PLANNED,
    )


class DefaultTrainingRunAssignmentRule(Protocol):
    """A rule a default training run assignment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTrainingRunAssignment) -> list[str]: ...


@dataclass
class DefaultTrainingRunAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultTrainingRunAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DefaultTrainingRunAssignmentRequiredTitleRule:
    message: str

    def check(self, item: DefaultTrainingRunAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTrainingRunAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTrainingRunAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTrainingRunAssignmentPinnedGuardRule:
    limit: float

    def check(self, item: DefaultTrainingRunAssignment) -> list[str]:
        if item.pinned and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultTrainingRunAssignmentValidator:
    """Runs every rule of a default training run assignment."""

    rules: list[DefaultTrainingRunAssignmentRule]

    def validate(self, item: DefaultTrainingRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTrainingRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTrainingRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_training_run_assignment_validator() -> DefaultTrainingRunAssignmentValidator:
    return DefaultTrainingRunAssignmentValidator(
        rules=[DefaultTrainingRunAssignmentAllowedCodeRule(allowed=["pending", "batched", "adaptive"]), DefaultTrainingRunAssignmentRequiredTitleRule(message="default training run assignment needs an entry"), DefaultTrainingRunAssignmentCodePrefixRule(prefix="OPS"), DefaultTrainingRunAssignmentPinnedGuardRule(limit=9.1)],
    )


class DefaultTrainingRunAssignmentStore(Protocol):
    """Keeps default training run assignments by code."""

    def find(self, code: str) -> DefaultTrainingRunAssignment | None: ...

    def save(self, item: DefaultTrainingRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTrainingRunAssignment]: ...


@dataclass
class MemoryDefaultTrainingRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTrainingRunAssignment]
    order: list[str]

    def find(self, code: str) -> DefaultTrainingRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTrainingRunAssignment) -> None:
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

    def list(self) -> list[DefaultTrainingRunAssignment]:
        out: list[DefaultTrainingRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_training_run_assignment_store() -> DefaultTrainingRunAssignmentStore:
    return MemoryDefaultTrainingRunAssignmentStore(items={}, order=[])


@dataclass
class CachedDefaultTrainingRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTrainingRunAssignmentStore
    entries: dict[str, DefaultTrainingRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTrainingRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTrainingRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTrainingRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTrainingRunAssignment]:
        return self.inner.list()


def new_cached_default_training_run_assignment_store(
    inner: MemoryDefaultTrainingRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultTrainingRunAssignmentStore:
    return CachedDefaultTrainingRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTrainingRunAssignmentQuery:
    """Selects default training run assignments. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTrainingRunAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTrainingRunAssignment]) -> list[DefaultTrainingRunAssignment]:
        matched: list[DefaultTrainingRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_training_run_assignments(
    store: DefaultTrainingRunAssignmentStore,
    query: DefaultTrainingRunAssignmentQuery,
) -> list[DefaultTrainingRunAssignment]:
    return query.apply(store.list())


def default_training_run_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_training_run_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def default_training_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90401.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90401.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_training_run_assignment_code(code: str) -> str:
    """Puts a default training run assignment code in its canonical DTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DTRA-"):
        return clean
    return f"DTRA-{clean.replace(' ', '-')}"


def summarize_training_run_requests_for_assignment(items: list[TrainingRunRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_training_run_assignments_from_request(
    items: list[TrainingRunRequest],
) -> list[DefaultTrainingRunAssignment]:
    out: list[DefaultTrainingRunAssignment] = []
    for item in items:
        derived = new_default_training_run_assignment(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_default_training_run_assignment(item: DefaultTrainingRunAssignment) -> str:
    return training_run_forecast_bucket(item.adjusted_volume())


def summarize_shadow_claims_for_assignment(items: list[ShadowClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_default_training_run_assignments_from_claim(
    items: list[ShadowClaim],
) -> list[DefaultTrainingRunAssignment]:
    out: list[DefaultTrainingRunAssignment] = []
    for item in items:
        derived = new_default_training_run_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_default_training_run_assignment(item: DefaultTrainingRunAssignment) -> float:
    return shadow_claim_weight(6, True)
