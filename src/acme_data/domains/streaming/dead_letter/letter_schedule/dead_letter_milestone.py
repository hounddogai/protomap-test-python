"""Dead letter milestones: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_summary.regional_partition_plan_summary import (
    classify_regional_partition_plan_summary,
)
from acme_data.domains.streaming.partition_plan.plan_summary.seasonal_partition_plan_milestone import (
    SeasonalPartitionPlanMilestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DeadLetterMilestoneStatus(StrEnum):
    """Where a dead letter milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterMilestone:
    """The record of a dead letter milestone and its current status."""

    code: str
    name: str
    visible: bool
    limit: int
    revision: int
    job_id: str
    owner_id: str
    status: DeadLetterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterMilestoneStatus) -> bool:
        match self.status:
            case DeadLetterMilestoneStatus.PLANNED:
                return next_ == DeadLetterMilestoneStatus.COMPLETED
            case DeadLetterMilestoneStatus.SCHEDULED:
                return next_ == DeadLetterMilestoneStatus.COMPLETED
            case DeadLetterMilestoneStatus.IN_PROGRESS:
                return next_ == DeadLetterMilestoneStatus.COMPLETED or next_ == DeadLetterMilestoneStatus.CANCELLED
            case DeadLetterMilestoneStatus.COMPLETED:
                match next_:
                    case DeadLetterMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(float(self.limit) * float(self.revision), 2)

    def copy(self) -> DeadLetterMilestone:
        return DeadLetterMilestone(
            code=self.code,
            name=self.name,
            visible=self.visible,
            limit=self.limit,
            revision=self.revision,
            job_id=self.job_id,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_milestone(code: str, name: str) -> DeadLetterMilestone:
    """Starts a dead letter milestone in status planned."""
    return DeadLetterMilestone(
        code=code,
        name=name,
        visible=False,
        limit=0,
        revision=0,
        job_id="",
        owner_id="",
        status=DeadLetterMilestoneStatus.PLANNED,
    )


class DeadLetterMilestoneRule(Protocol):
    """A rule a dead letter milestone must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterMilestone) -> list[str]: ...


@dataclass
class DeadLetterMilestoneAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: DeadLetterMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is missing"]
        return []


@dataclass
class DeadLetterMilestoneOwnerIdLengthRule:
    max_length: int

    def check(self, item: DeadLetterMilestone) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterMilestoneJobIdLengthRule:
    max_length: int

    def check(self, item: DeadLetterMilestone) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterMilestoneVisibleGuardRule:
    limit: int

    def check(self, item: DeadLetterMilestone) -> list[str]:
        if item.visible and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while visible"]
        return []


@dataclass
class DeadLetterMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterMilestoneValidator:
    """Runs every rule of a dead letter milestone."""

    rules: list[DeadLetterMilestoneRule]

    def validate(self, item: DeadLetterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_milestone_validator() -> DeadLetterMilestoneValidator:
    return DeadLetterMilestoneValidator(
        rules=[DeadLetterMilestoneAllowedJobIdRule(allowed=["batched", "pending", "tiered"]), DeadLetterMilestoneOwnerIdLengthRule(max_length=32), DeadLetterMilestoneJobIdLengthRule(max_length=80), DeadLetterMilestoneCodePrefixRule(prefix="REF"), DeadLetterMilestoneVisibleGuardRule(limit=32), DeadLetterMilestoneCodeLengthRule(max_length=86400)],
    )


class DeadLetterMilestoneStore(Protocol):
    """Keeps dead letter milestones by code."""

    def find(self, code: str) -> DeadLetterMilestone | None: ...

    def save(self, item: DeadLetterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterMilestone]: ...


@dataclass
class MemoryDeadLetterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterMilestone]
    order: list[str]

    def find(self, code: str) -> DeadLetterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterMilestone) -> None:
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

    def list(self) -> list[DeadLetterMilestone]:
        out: list[DeadLetterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_milestone_store() -> DeadLetterMilestoneStore:
    return MemoryDeadLetterMilestoneStore(items={}, order=[])


@dataclass
class CachedDeadLetterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterMilestoneStore
    entries: dict[str, DeadLetterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterMilestone]:
        return self.inner.list()


def new_cached_dead_letter_milestone_store(
    inner: MemoryDeadLetterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterMilestoneStore:
    return CachedDeadLetterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterMilestoneQuery:
    """Selects dead letter milestones. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterMilestone]) -> list[DeadLetterMilestone]:
        matched: list[DeadLetterMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_milestones(
    store: DeadLetterMilestoneStore,
    query: DeadLetterMilestoneQuery,
) -> list[DeadLetterMilestone]:
    return query.apply(store.list())


@dataclass
class DeadLetterMilestoneView:
    """How screens and exports show a dead letter milestone."""

    code: str
    name: str
    visible_text: str
    limit: str
    revision: str
    job_id: str
    owner_id_text: str
    status_label: str


def to_dead_letter_milestone_view(item: DeadLetterMilestone) -> DeadLetterMilestoneView:
    return DeadLetterMilestoneView(
        code=item.code,
        name=truncate(item.name, 80),
        visible_text=f"{item.visible}",
        limit=str(item.limit),
        revision=str(item.revision),
        job_id=item.job_id,
        owner_id_text=truncate(item.owner_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_milestone_views(items: list[DeadLetterMilestone]) -> list[DeadLetterMilestoneView]:
    views: list[DeadLetterMilestoneView] = []
    for item in items:
        views.append(to_dead_letter_milestone_view(item))
    return views


def sum_dead_letter_milestone_view(view: DeadLetterMilestoneView) -> float:
    parsed_limit = int(view.limit)
    parsed_revision = int(view.revision)
    return float(parsed_limit) + float(parsed_revision)


def probe_dead_letter_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_dead_letter_milestone(score: float) -> str:
    """Names the band a dead letter milestone score falls in."""
    if score < 5.5:
        return "watch"
    if score < 36.3:
        return "minimal"
    if score < 83.3:
        return "critical"
    if score < 84.7:
        return "low"
    return "medium"


def dead_letter_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_partition_plan_milestones_for_milestone(
    items: list[SeasonalPartitionPlanMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_dead_letter_milestones_from_milestone(
    items: list[SeasonalPartitionPlanMilestone],
) -> list[DeadLetterMilestone]:
    out: list[DeadLetterMilestone] = []
    for item in items:
        derived = new_dead_letter_milestone(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_dead_letter_milestone(item: DeadLetterMilestone) -> str:
    return classify_regional_partition_plan_summary(item.net_volume())
