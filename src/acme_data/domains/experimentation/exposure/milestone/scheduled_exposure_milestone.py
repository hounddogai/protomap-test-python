"""Scheduled exposure milestones: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.claim.experiment_template import (
    ExperimentTemplate,
    classify_experiment_template,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ScheduledExposureMilestoneStatus(StrEnum):
    """Where a scheduled exposure milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledExposureMilestone:
    """A scheduled exposure milestone. Its code is unique within a tenant."""

    code: str
    title: str
    active: bool
    row_count: int
    expires_at: int
    created_at: int
    reviewer: str
    sequence: int
    name: str
    sample_rate: float
    status: ScheduledExposureMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExposureMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExposureMilestoneStatus) -> bool:
        match self.status:
            case ScheduledExposureMilestoneStatus.PLANNED:
                match next_:
                    case ScheduledExposureMilestoneStatus.SCHEDULED:
                        return True
                return False
            case ScheduledExposureMilestoneStatus.SCHEDULED:
                match next_:
                    case ScheduledExposureMilestoneStatus.IN_PROGRESS | ScheduledExposureMilestoneStatus.CANCELLED:
                        return True
                return False
            case ScheduledExposureMilestoneStatus.IN_PROGRESS:
                return next_ == ScheduledExposureMilestoneStatus.CANCELLED
            case ScheduledExposureMilestoneStatus.COMPLETED:
                return next_ == ScheduledExposureMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledExposureMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled exposure milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.sequence) * float(self.created_at), 2)

    def copy(self) -> ScheduledExposureMilestone:
        return ScheduledExposureMilestone(
            code=self.code,
            title=self.title,
            active=self.active,
            row_count=self.row_count,
            expires_at=self.expires_at,
            created_at=self.created_at,
            reviewer=self.reviewer,
            sequence=self.sequence,
            name=self.name,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_exposure_milestone(code: str, title: str) -> ScheduledExposureMilestone:
    """Starts a scheduled exposure milestone in status planned."""
    return ScheduledExposureMilestone(
        code=code,
        title=title,
        active=False,
        row_count=0,
        expires_at=0,
        created_at=0,
        reviewer="",
        sequence=0,
        name="",
        sample_rate=0.0,
        status=ScheduledExposureMilestoneStatus.PLANNED,
    )


class ScheduledExposureMilestoneRule(Protocol):
    """A rule a scheduled exposure milestone must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExposureMilestone) -> list[str]: ...


@dataclass
class ScheduledExposureMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledExposureMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExposureMilestoneReviewerLengthRule:
    max_length: int

    def check(self, item: ScheduledExposureMilestone) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExposureMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExposureMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExposureMilestoneNameLengthRule:
    max_length: int

    def check(self, item: ScheduledExposureMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExposureMilestoneValidator:
    """Runs every rule of a scheduled exposure milestone."""

    rules: list[ScheduledExposureMilestoneRule]

    def validate(self, item: ScheduledExposureMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExposureMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExposureMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_exposure_milestone_validator() -> ScheduledExposureMilestoneValidator:
    return ScheduledExposureMilestoneValidator(
        rules=[ScheduledExposureMilestoneTitleLengthRule(max_length=80), ScheduledExposureMilestoneReviewerLengthRule(max_length=86400), ScheduledExposureMilestoneCodePrefixRule(prefix="X"), ScheduledExposureMilestoneNameLengthRule(max_length=1000)],
    )


class ScheduledExposureMilestoneStore(Protocol):
    """Keeps scheduled exposure milestones by code."""

    def find(self, code: str) -> ScheduledExposureMilestone | None: ...

    def save(self, item: ScheduledExposureMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExposureMilestone]: ...


@dataclass
class MemoryScheduledExposureMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExposureMilestone]
    order: list[str]

    def find(self, code: str) -> ScheduledExposureMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExposureMilestone) -> None:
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

    def list(self) -> list[ScheduledExposureMilestone]:
        out: list[ScheduledExposureMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_exposure_milestone_store() -> ScheduledExposureMilestoneStore:
    return MemoryScheduledExposureMilestoneStore(items={}, order=[])


@dataclass
class CachedScheduledExposureMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExposureMilestoneStore
    entries: dict[str, ScheduledExposureMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExposureMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExposureMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExposureMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExposureMilestone]:
        return self.inner.list()


def new_cached_scheduled_exposure_milestone_store(
    inner: MemoryScheduledExposureMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExposureMilestoneStore:
    return CachedScheduledExposureMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExposureMilestoneQuery:
    """Selects scheduled exposure milestones. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExposureMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExposureMilestone]) -> list[ScheduledExposureMilestone]:
        matched: list[ScheduledExposureMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_exposure_milestones(
    store: ScheduledExposureMilestoneStore,
    query: ScheduledExposureMilestoneQuery,
) -> list[ScheduledExposureMilestone]:
    return query.apply(store.list())


class ScheduledExposureMilestoneStep(Protocol):
    """One step of the scheduled exposure milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExposureMilestone, value: float) -> float: ...


@dataclass
class FlaggedScheduledExposureMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledExposureMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledExposureMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExposureMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledExposureMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledExposureMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledExposureMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExposureMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledExposureMilestoneEngine:
    """Runs the scheduled exposure milestone steps in order and keeps a trace of each."""

    steps: list[ScheduledExposureMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledExposureMilestone) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[ScheduledExposureMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_exposure_milestone_engine(flags: Registry) -> ScheduledExposureMilestoneEngine:
    return ScheduledExposureMilestoneEngine(
        steps=[FlaggedScheduledExposureMilestoneAdjuster(flags=flags, flag="scheduled-exposure-milestone-scheduled", percent=-3.0), MinimumScheduledExposureMilestoneAdjuster(minimum=45.8), PercentScheduledExposureMilestoneAdjuster(percent=-24.8), CapScheduledExposureMilestoneAdjuster(cap=39871.0)],
        trace=[],
        floor=2.8,
        ceiling=78400.6,
    )


@dataclass
class ScheduledExposureMilestoneCoordinator:
    """Moves scheduled exposure milestones through their life cycle and keeps a journal of what it did."""

    store: ScheduledExposureMilestoneStore
    validator: ScheduledExposureMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledExposureMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExposureMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExposureMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_exposure_milestone_coordinator(
    store: ScheduledExposureMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledExposureMilestoneCoordinator:
    return ScheduledExposureMilestoneCoordinator(
        store=store,
        validator=default_scheduled_exposure_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_exposure_milestone_engine(flags),
    )


def normalize_scheduled_exposure_milestone_code(code: str) -> str:
    """Puts a scheduled exposure milestone code in its canonical SEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEM-"):
        return clean
    return f"SEM-{clean.replace(' ', '-')}"


def scheduled_exposure_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_exposure_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_experiment_templates_for_milestone(items: list[ExperimentTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_exposure_milestones_from_template(
    items: list[ExperimentTemplate],
) -> list[ScheduledExposureMilestone]:
    out: list[ScheduledExposureMilestone] = []
    for item in items:
        derived = new_scheduled_exposure_milestone(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_scheduled_exposure_milestone(item: ScheduledExposureMilestone) -> str:
    return classify_experiment_template(item.weighted_volume())
