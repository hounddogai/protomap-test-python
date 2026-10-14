"""Evaluation adjustments: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.tier.deployment_tier import DeploymentTier, classify_deployment_tier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class EvaluationAdjustmentStatus(StrEnum):
    """Where a evaluation adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class EvaluationAdjustment:
    """A evaluation adjustment. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    limit: int
    retries: int
    owner_team: str
    pinned: bool
    ceiling: float
    maximum: float
    column: str
    accuracy: float
    status: EvaluationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: EvaluationAdjustmentStatus) -> bool:
        match self.status:
            case EvaluationAdjustmentStatus.PLANNED:
                match next_:
                    case EvaluationAdjustmentStatus.IN_PROGRESS | EvaluationAdjustmentStatus.COMPLETED:
                        return True
                return False
            case EvaluationAdjustmentStatus.SCHEDULED:
                match next_:
                    case EvaluationAdjustmentStatus.IN_PROGRESS | EvaluationAdjustmentStatus.CANCELLED:
                        return True
                return False
            case EvaluationAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case EvaluationAdjustmentStatus.COMPLETED:
                        return True
                return False
            case EvaluationAdjustmentStatus.COMPLETED:
                match next_:
                    case EvaluationAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(self.accuracy + float(self.retries), 2)

    def copy(self) -> EvaluationAdjustment:
        return EvaluationAdjustment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            limit=self.limit,
            retries=self.retries,
            owner_team=self.owner_team,
            pinned=self.pinned,
            ceiling=self.ceiling,
            maximum=self.maximum,
            column=self.column,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_evaluation_adjustment(code: str, label: str) -> EvaluationAdjustment:
    """Starts a evaluation adjustment in status planned."""
    return EvaluationAdjustment(
        code=code,
        label=label,
        grace_days=0,
        limit=0,
        retries=0,
        owner_team="",
        pinned=False,
        ceiling=0.0,
        maximum=0.0,
        column="",
        accuracy=0.0,
        status=EvaluationAdjustmentStatus.PLANNED,
    )


class EvaluationAdjustmentRule(Protocol):
    """A rule a evaluation adjustment must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationAdjustment) -> list[str]: ...


@dataclass
class EvaluationAdjustmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationAdjustment) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class EvaluationAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: EvaluationAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationAdjustmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationAdjustment) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class EvaluationAdjustmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: EvaluationAdjustment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationAdjustmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: EvaluationAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class EvaluationAdjustmentValidator:
    """Runs every rule of a evaluation adjustment."""

    rules: list[EvaluationAdjustmentRule]

    def validate(self, item: EvaluationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_adjustment_validator() -> EvaluationAdjustmentValidator:
    return EvaluationAdjustmentValidator(
        rules=[EvaluationAdjustmentCeilingRangeRule(min=4.4, max=986.7), EvaluationAdjustmentCodeLengthRule(max_length=255), EvaluationAdjustmentRequiredLabelRule(message="evaluation adjustment needs this field"), EvaluationAdjustmentLimitRangeRule(min=80, max=80), EvaluationAdjustmentRequiredOwnerTeamRule(message="evaluation adjustment needs this field"), EvaluationAdjustmentAllowedLabelRule(allowed=["default"])],
    )


class EvaluationAdjustmentStore(Protocol):
    """Keeps evaluation adjustments by code."""

    def find(self, code: str) -> EvaluationAdjustment | None: ...

    def save(self, item: EvaluationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationAdjustment]: ...


@dataclass
class MemoryEvaluationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationAdjustment]
    order: list[str]

    def find(self, code: str) -> EvaluationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationAdjustment) -> None:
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

    def list(self) -> list[EvaluationAdjustment]:
        out: list[EvaluationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_adjustment_store() -> EvaluationAdjustmentStore:
    return MemoryEvaluationAdjustmentStore(items={}, order=[])


@dataclass
class CachedEvaluationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationAdjustmentStore
    entries: dict[str, EvaluationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationAdjustment]:
        return self.inner.list()


def new_cached_evaluation_adjustment_store(
    inner: MemoryEvaluationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> EvaluationAdjustmentStore:
    return CachedEvaluationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationAdjustmentQuery:
    """Selects evaluation adjustments. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationAdjustment]) -> list[EvaluationAdjustment]:
        matched: list[EvaluationAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_adjustments(
    store: EvaluationAdjustmentStore,
    query: EvaluationAdjustmentQuery,
) -> list[EvaluationAdjustment]:
    return query.apply(store.list())


def normalize_evaluation_adjustment_code(code: str) -> str:
    """Puts a evaluation adjustment code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"


def classify_evaluation_adjustment(score: float) -> str:
    """Names the band a evaluation adjustment score falls in."""
    if score < 29.0:
        return "watch"
    if score < 39.5:
        return "minimal"
    if score < 94.2:
        return "medium"
    return "ok"


def evaluation_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_deployment_tiers_for_adjustment(items: list[DeploymentTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_evaluation_adjustments_from_tier(items: list[DeploymentTier]) -> list[EvaluationAdjustment]:
    out: list[EvaluationAdjustment] = []
    for item in items:
        derived = new_evaluation_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_evaluation_adjustment(item: EvaluationAdjustment) -> str:
    return classify_deployment_tier(item.projected_exposure())
