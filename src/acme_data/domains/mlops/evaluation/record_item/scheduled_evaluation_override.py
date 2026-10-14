"""Scheduled evaluation overrides: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.allocation.seasonal_deployment_reservation import (
    SeasonalDeploymentReservation,
    seasonal_deployment_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledEvaluationOverrideStatus(StrEnum):
    """Where a scheduled evaluation override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledEvaluationOverride:
    """The record of a scheduled evaluation override and its current status."""

    code: str
    name: str
    row_count: int
    description: str
    starts_at: int
    freshness_hours: int
    country: str
    status: ScheduledEvaluationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationOverrideStatus) -> bool:
        match self.status:
            case ScheduledEvaluationOverrideStatus.REQUESTED:
                return next_ == ScheduledEvaluationOverrideStatus.GRANTED or next_ == ScheduledEvaluationOverrideStatus.EXPIRED
            case ScheduledEvaluationOverrideStatus.GRANTED:
                return next_ == ScheduledEvaluationOverrideStatus.REVOKED
            case ScheduledEvaluationOverrideStatus.REVOKED:
                return next_ == ScheduledEvaluationOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledEvaluationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled evaluation override'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.row_count) - float(self.freshness_hours), 2)

    def copy(self) -> ScheduledEvaluationOverride:
        return ScheduledEvaluationOverride(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            description=self.description,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_evaluation_override(code: str, name: str) -> ScheduledEvaluationOverride:
    """Starts a scheduled evaluation override in status requested."""
    return ScheduledEvaluationOverride(
        code=code,
        name=name,
        row_count=0,
        description="",
        starts_at=0,
        freshness_hours=0,
        country="",
        status=ScheduledEvaluationOverrideStatus.REQUESTED,
    )


class ScheduledEvaluationOverrideRule(Protocol):
    """A rule a scheduled evaluation override must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationOverride) -> list[str]: ...


@dataclass
class ScheduledEvaluationOverrideRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledEvaluationOverride) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationOverrideRequiredCodeRule:
    message: str

    def check(self, item: ScheduledEvaluationOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationOverrideStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledEvaluationOverride) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledEvaluationOverrideValidator:
    """Runs every rule of a scheduled evaluation override."""

    rules: list[ScheduledEvaluationOverrideRule]

    def validate(self, item: ScheduledEvaluationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledEvaluationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_override_validator() -> ScheduledEvaluationOverrideValidator:
    return ScheduledEvaluationOverrideValidator(
        rules=[ScheduledEvaluationOverrideRequiredDescriptionRule(message="scheduled evaluation override needs this field"), ScheduledEvaluationOverrideRequiredCodeRule(message="scheduled evaluation override needs a value"), ScheduledEvaluationOverrideStartsAtRangeRule(min=32, max=1000)],
    )


class ScheduledEvaluationOverrideStore(Protocol):
    """Keeps scheduled evaluation overrides by code."""

    def find(self, code: str) -> ScheduledEvaluationOverride | None: ...

    def save(self, item: ScheduledEvaluationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationOverride]: ...


@dataclass
class MemoryScheduledEvaluationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationOverride]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationOverride) -> None:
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

    def list(self) -> list[ScheduledEvaluationOverride]:
        out: list[ScheduledEvaluationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_override_store() -> ScheduledEvaluationOverrideStore:
    return MemoryScheduledEvaluationOverrideStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationOverrideStore
    entries: dict[str, ScheduledEvaluationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationOverride]:
        return self.inner.list()


def new_cached_scheduled_evaluation_override_store(
    inner: MemoryScheduledEvaluationOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationOverrideStore:
    return CachedScheduledEvaluationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationOverrideQuery:
    """Selects scheduled evaluation overrides. Empty fields match all."""

    country: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationOverride]) -> list[ScheduledEvaluationOverride]:
        matched: list[ScheduledEvaluationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_overrides(
    store: ScheduledEvaluationOverrideStore,
    query: ScheduledEvaluationOverrideQuery,
) -> list[ScheduledEvaluationOverride]:
    return query.apply(store.list())


@dataclass
class ScheduledEvaluationOverrideView:
    """How screens and exports show a scheduled evaluation override."""

    code: str
    name: str
    row_count_text: str
    description: str
    starts_at_text: str
    freshness_hours: str
    country: str
    status_label: str


def to_scheduled_evaluation_override_view(item: ScheduledEvaluationOverride) -> ScheduledEvaluationOverrideView:
    return ScheduledEvaluationOverrideView(
        code=item.code,
        name=item.name,
        row_count_text=str(item.row_count),
        description=item.description,
        starts_at_text=str(item.starts_at),
        freshness_hours=str(item.freshness_hours),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_override_views(
    items: list[ScheduledEvaluationOverride],
) -> list[ScheduledEvaluationOverrideView]:
    views: list[ScheduledEvaluationOverrideView] = []
    for item in items:
        views.append(to_scheduled_evaluation_override_view(item))
    return views


def sum_scheduled_evaluation_override_view(view: ScheduledEvaluationOverrideView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_starts_at = int(view.starts_at_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_row_count) + float(parsed_starts_at) + float(parsed_freshness_hours)


@dataclass
class ScheduledEvaluationOverrideWorkflow:
    """Moves scheduled evaluation overrides through their life cycle and keeps a journal of what it did."""

    store: ScheduledEvaluationOverrideStore
    validator: ScheduledEvaluationOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledEvaluationOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledEvaluationOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_evaluation_override_workflow(
    store: ScheduledEvaluationOverrideStore,
    clock: Clock,
) -> ScheduledEvaluationOverrideWorkflow:
    return ScheduledEvaluationOverrideWorkflow(
        store=store,
        validator=default_scheduled_evaluation_override_validator(),
        clock=clock,
        journal=[],
    )


def classify_scheduled_evaluation_override(score: float) -> str:
    """Names the band a scheduled evaluation override score falls in."""
    if score < 12.5:
        return "critical"
    if score < 63.5:
        return "elevated"
    return "low"


def probe_scheduled_evaluation_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-evaluation-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_evaluation_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78788.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78788.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_deployment_reservations_for_override(
    items: list[SeasonalDeploymentReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_scheduled_evaluation_overrides_from_reservation(
    items: list[SeasonalDeploymentReservation],
) -> list[ScheduledEvaluationOverride]:
    out: list[ScheduledEvaluationOverride] = []
    for item in items:
        derived = new_scheduled_evaluation_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_scheduled_evaluation_override(item: ScheduledEvaluationOverride) -> str:
    return seasonal_deployment_reservation_bucket(item.effective_value())
