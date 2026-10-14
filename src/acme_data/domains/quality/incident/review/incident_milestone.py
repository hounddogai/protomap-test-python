"""Incident milestones: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class IncidentMilestoneStatus(StrEnum):
    """Where a incident milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IncidentMilestone:
    """One incident milestone, with what the planners need to act on it."""

    code: str
    name: str
    attempts: int
    rate: float
    summary: str
    archived: bool
    accuracy: float
    capacity: int
    category: str
    expires_at: int
    phone: str
    status: IncidentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IncidentMilestoneStatus) -> bool:
        match self.status:
            case IncidentMilestoneStatus.NEW:
                return next_ == IncidentMilestoneStatus.FAILED
            case IncidentMilestoneStatus.QUEUED:
                return next_ == IncidentMilestoneStatus.DONE
            case IncidentMilestoneStatus.RUNNING:
                return next_ == IncidentMilestoneStatus.FAILED
            case IncidentMilestoneStatus.DONE:
                match next_:
                    case IncidentMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.rate - float(self.capacity), 2)

    def copy(self) -> IncidentMilestone:
        return IncidentMilestone(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            rate=self.rate,
            summary=self.summary,
            archived=self.archived,
            accuracy=self.accuracy,
            capacity=self.capacity,
            category=self.category,
            expires_at=self.expires_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_incident_milestone(code: str, name: str) -> IncidentMilestone:
    """Starts a incident milestone in status new."""
    return IncidentMilestone(
        code=code,
        name=name,
        attempts=0,
        rate=0.0,
        summary="",
        archived=False,
        accuracy=0.0,
        capacity=0,
        category="",
        expires_at=0,
        phone="",
        status=IncidentMilestoneStatus.NEW,
    )


class IncidentMilestoneRule(Protocol):
    """A rule a incident milestone must pass. Check returns its problems, or none."""

    def check(self, item: IncidentMilestone) -> list[str]: ...


@dataclass
class IncidentMilestoneAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: IncidentMilestone) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class IncidentMilestoneCategoryLengthRule:
    max_length: int

    def check(self, item: IncidentMilestone) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentMilestoneCapacityRangeRule:
    min: int
    max: int

    def check(self, item: IncidentMilestone) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class IncidentMilestoneSummaryLengthRule:
    max_length: int

    def check(self, item: IncidentMilestone) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentMilestoneValidator:
    """Runs every rule of a incident milestone."""

    rules: list[IncidentMilestoneRule]

    def validate(self, item: IncidentMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_milestone_validator() -> IncidentMilestoneValidator:
    return IncidentMilestoneValidator(
        rules=[IncidentMilestoneAttemptsRangeRule(min=1000, max=86400), IncidentMilestoneCategoryLengthRule(max_length=86400), IncidentMilestoneCapacityRangeRule(min=32, max=3600), IncidentMilestoneSummaryLengthRule(max_length=120)],
    )


class IncidentMilestoneStore(Protocol):
    """Keeps incident milestones by code."""

    def find(self, code: str) -> IncidentMilestone | None: ...

    def save(self, item: IncidentMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentMilestone]: ...


@dataclass
class MemoryIncidentMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentMilestone]
    order: list[str]

    def find(self, code: str) -> IncidentMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentMilestone) -> None:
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

    def list(self) -> list[IncidentMilestone]:
        out: list[IncidentMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_milestone_store() -> IncidentMilestoneStore:
    return MemoryIncidentMilestoneStore(items={}, order=[])


@dataclass
class CachedIncidentMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentMilestoneStore
    entries: dict[str, IncidentMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentMilestone]:
        return self.inner.list()


def new_cached_incident_milestone_store(
    inner: MemoryIncidentMilestoneStore,
    ttl: int,
    clock: Clock,
) -> IncidentMilestoneStore:
    return CachedIncidentMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentMilestoneQuery:
    """Selects incident milestones. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentMilestone) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentMilestone]) -> list[IncidentMilestone]:
        matched: list[IncidentMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_milestones(
    store: IncidentMilestoneStore,
    query: IncidentMilestoneQuery,
) -> list[IncidentMilestone]:
    return query.apply(store.list())


class IncidentMilestoneFactor(Protocol):
    """One step of the incident milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentMilestone, value: float) -> float: ...


@dataclass
class PercentIncidentMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIncidentMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryIncidentMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: IncidentMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapIncidentMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedIncidentMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIncidentMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentMilestoneEngine:
    """Runs the incident milestone steps in order and keeps a trace of each."""

    steps: list[IncidentMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentMilestone) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_milestone_engine(flags: Registry) -> IncidentMilestoneEngine:
    return IncidentMilestoneEngine(
        steps=[PercentIncidentMilestoneAdjuster(percent=24.3), TieredIncidentMilestoneAdjuster(bounds=[272.0, 995.0], rates=[1.02, 0.99]), CategoryIncidentMilestoneAdjuster(factors={"north": 1.31}), CapIncidentMilestoneAdjuster(cap=18552.0), FlaggedIncidentMilestoneAdjuster(flags=flags, flag="incident-milestone-scheduled", percent=-6.9), MinimumIncidentMilestoneAdjuster(minimum=23.6)],
        trace=[],
        floor=0.3,
        ceiling=89215.0,
    )


@dataclass
class IncidentMilestoneView:
    """How screens and exports show a incident milestone."""

    code_text: str
    name: str
    attempts: str
    rate: str
    summary: str
    archived: str
    accuracy: str
    capacity: str
    category: str
    expires_at: str
    phone: str
    status_label: str


def to_incident_milestone_view(item: IncidentMilestone) -> IncidentMilestoneView:
    return IncidentMilestoneView(
        code_text=item.code,
        name=item.name,
        attempts=str(item.attempts),
        rate=format(item.rate, ".2f"),
        summary=truncate(item.summary, 120),
        archived=f"{item.archived}",
        accuracy=format(item.accuracy, ".2f"),
        capacity=str(item.capacity),
        category=truncate(item.category, 64),
        expires_at=str(item.expires_at),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_incident_milestone_views(items: list[IncidentMilestone]) -> list[IncidentMilestoneView]:
    views: list[IncidentMilestoneView] = []
    for item in items:
        views.append(to_incident_milestone_view(item))
    return views


def sum_incident_milestone_view(view: IncidentMilestoneView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_rate = float(view.rate)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_attempts) + parsed_rate + parsed_accuracy


@dataclass
class IncidentMilestoneDesk:
    """Moves incident milestones through their life cycle and keeps a journal of what it did."""

    store: IncidentMilestoneStore
    validator: IncidentMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: IncidentMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_incident_milestone_desk(
    store: IncidentMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> IncidentMilestoneDesk:
    return IncidentMilestoneDesk(
        store=store,
        validator=default_incident_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_milestone_engine(flags),
    )


def classify_incident_milestone(score: float) -> str:
    """Names the band a incident milestone score falls in."""
    if score < 14.1:
        return "low"
    if score < 33.3:
        return "minimal"
    if score < 73.2:
        return "watch"
    if score < 91.4:
        return "ok"
    return "critical"


def incident_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def incident_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def incident_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84788.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84788.0:
            break
        spent += amount
        accepted += 1
    return accepted
