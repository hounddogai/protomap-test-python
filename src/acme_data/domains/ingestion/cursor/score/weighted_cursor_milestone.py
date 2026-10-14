"""Weighted cursor milestones: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.request.cursor_adjustment import CursorAdjustment
from acme_data.domains.ingestion.cursor.request.lenient_cursor_exception import classify_lenient_cursor_exception
from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.default_throttle_policy import (
    DefaultThrottlePolicy,
)
from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.throttle_plan import classify_throttle_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedCursorMilestoneStatus(StrEnum):
    """Where a weighted cursor milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedCursorMilestone:
    """The record of a weighted cursor milestone and its current status."""

    code: str
    label: str
    summary: str
    ends_at: int
    freshness_hours: int
    maximum: float
    reviewer: str
    currency: str
    partition: str
    discount: float
    status: WeightedCursorMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCursorMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedCursorMilestoneStatus) -> bool:
        match self.status:
            case WeightedCursorMilestoneStatus.PROPOSED:
                match next_:
                    case WeightedCursorMilestoneStatus.APPROVED:
                        return True
                return False
            case WeightedCursorMilestoneStatus.APPROVED:
                return next_ == WeightedCursorMilestoneStatus.WITHDRAWN
            case WeightedCursorMilestoneStatus.REJECTED:
                match next_:
                    case WeightedCursorMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCursorMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cursor milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted cursor milestone'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.freshness_hours) - self.maximum, 2)

    def copy(self) -> WeightedCursorMilestone:
        return WeightedCursorMilestone(
            code=self.code,
            label=self.label,
            summary=self.summary,
            ends_at=self.ends_at,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            reviewer=self.reviewer,
            currency=self.currency,
            partition=self.partition,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_cursor_milestone(code: str, label: str) -> WeightedCursorMilestone:
    """Starts a weighted cursor milestone in status proposed."""
    return WeightedCursorMilestone(
        code=code,
        label=label,
        summary="",
        ends_at=0,
        freshness_hours=0,
        maximum=0.0,
        reviewer="",
        currency="",
        partition="",
        discount=0.0,
        status=WeightedCursorMilestoneStatus.PROPOSED,
    )


class WeightedCursorMilestoneRule(Protocol):
    """A rule a weighted cursor milestone must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCursorMilestone) -> list[str]: ...


@dataclass
class WeightedCursorMilestoneRequiredLabelRule:
    message: str

    def check(self, item: WeightedCursorMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCursorMilestoneRequiredSummaryRule:
    message: str

    def check(self, item: WeightedCursorMilestone) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCursorMilestoneReviewerLengthRule:
    max_length: int

    def check(self, item: WeightedCursorMilestone) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorMilestoneValidator:
    """Runs every rule of a weighted cursor milestone."""

    rules: list[WeightedCursorMilestoneRule]

    def validate(self, item: WeightedCursorMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCursorMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCursorMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cursor_milestone_validator() -> WeightedCursorMilestoneValidator:
    return WeightedCursorMilestoneValidator(
        rules=[WeightedCursorMilestoneRequiredLabelRule(message="weighted cursor milestone needs a value"), WeightedCursorMilestoneRequiredSummaryRule(message="weighted cursor milestone needs a value"), WeightedCursorMilestoneReviewerLengthRule(max_length=3600)],
    )


class WeightedCursorMilestoneStore(Protocol):
    """Keeps weighted cursor milestones by code."""

    def find(self, code: str) -> WeightedCursorMilestone | None: ...

    def save(self, item: WeightedCursorMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCursorMilestone]: ...


@dataclass
class MemoryWeightedCursorMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCursorMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedCursorMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCursorMilestone) -> None:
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

    def list(self) -> list[WeightedCursorMilestone]:
        out: list[WeightedCursorMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cursor_milestone_store() -> WeightedCursorMilestoneStore:
    return MemoryWeightedCursorMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedCursorMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCursorMilestoneStore
    entries: dict[str, WeightedCursorMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCursorMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCursorMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCursorMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCursorMilestone]:
        return self.inner.list()


def new_cached_weighted_cursor_milestone_store(
    inner: MemoryWeightedCursorMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedCursorMilestoneStore:
    return CachedWeightedCursorMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCursorMilestoneQuery:
    """Selects weighted cursor milestones. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCursorMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCursorMilestone]) -> list[WeightedCursorMilestone]:
        matched: list[WeightedCursorMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cursor_milestones(
    store: WeightedCursorMilestoneStore,
    query: WeightedCursorMilestoneQuery,
) -> list[WeightedCursorMilestone]:
    return query.apply(store.list())


@dataclass
class WeightedCursorMilestoneService:
    """Moves weighted cursor milestones through their life cycle and keeps a journal of what it did."""

    store: WeightedCursorMilestoneStore
    validator: WeightedCursorMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCursorMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCursorMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_cursor_milestone_service(
    store: WeightedCursorMilestoneStore,
    clock: Clock,
) -> WeightedCursorMilestoneService:
    return WeightedCursorMilestoneService(
        store=store,
        validator=default_weighted_cursor_milestone_validator(),
        clock=clock,
        journal=[],
    )


def probe_weighted_cursor_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cursor-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_cursor_milestone_code(code: str) -> str:
    """Puts a weighted cursor milestone code in its canonical WCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCM-"):
        return clean
    return f"WCM-{clean.replace(' ', '-')}"


def classify_weighted_cursor_milestone(score: float) -> str:
    """Names the band a weighted cursor milestone score falls in."""
    if score < 10.5:
        return "low"
    if score < 43.7:
        return "watch"
    if score < 71.6:
        return "medium"
    if score < 83.9:
        return "ok"
    return "minimal"


def weighted_cursor_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_cursor_adjustments_for_milestone(items: list[CursorAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_cursor_milestones_from_adjustment(
    items: list[CursorAdjustment],
) -> list[WeightedCursorMilestone]:
    out: list[WeightedCursorMilestone] = []
    for item in items:
        derived = new_weighted_cursor_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_weighted_cursor_milestone(item: WeightedCursorMilestone) -> str:
    return classify_lenient_cursor_exception(item.projected_exposure())


def summarize_default_throttle_policies_for_milestone(items: list[DefaultThrottlePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_cursor_milestones_from_policy(
    items: list[DefaultThrottlePolicy],
) -> list[WeightedCursorMilestone]:
    out: list[WeightedCursorMilestone] = []
    for item in items:
        derived = new_weighted_cursor_milestone(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_weighted_cursor_milestone(item: WeightedCursorMilestone) -> str:
    return classify_throttle_plan(item.projected_exposure())
