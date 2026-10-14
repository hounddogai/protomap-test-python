"""Adaptive sync run milestones: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveSyncRunMilestoneStatus(StrEnum):
    """Where a adaptive sync run milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveSyncRunMilestone:
    """A adaptive sync run milestone. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    country: str
    floor_value: float
    weight: float
    maximum: float
    quantity: int
    tags: list[str]
    freshness_hours: int
    duration_minutes: int
    status: AdaptiveSyncRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSyncRunMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSyncRunMilestoneStatus) -> bool:
        match self.status:
            case AdaptiveSyncRunMilestoneStatus.DRAFT:
                return next_ == AdaptiveSyncRunMilestoneStatus.PENDING or next_ == AdaptiveSyncRunMilestoneStatus.CLOSED
            case AdaptiveSyncRunMilestoneStatus.PENDING:
                match next_:
                    case AdaptiveSyncRunMilestoneStatus.ACTIVE | AdaptiveSyncRunMilestoneStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveSyncRunMilestoneStatus.ACTIVE:
                match next_:
                    case AdaptiveSyncRunMilestoneStatus.SUSPENDED | AdaptiveSyncRunMilestoneStatus.CLOSED:
                        return True
                return False
            case AdaptiveSyncRunMilestoneStatus.SUSPENDED:
                match next_:
                    case AdaptiveSyncRunMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSyncRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive sync run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(self.floor_value * float(self.quantity), 2)

    def copy(self) -> AdaptiveSyncRunMilestone:
        return AdaptiveSyncRunMilestone(
            code=self.code,
            name=self.name,
            notes=self.notes,
            country=self.country,
            floor_value=self.floor_value,
            weight=self.weight,
            maximum=self.maximum,
            quantity=self.quantity,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_sync_run_milestone(code: str, name: str) -> AdaptiveSyncRunMilestone:
    """Starts a adaptive sync run milestone in status draft."""
    return AdaptiveSyncRunMilestone(
        code=code,
        name=name,
        notes="",
        country="",
        floor_value=0.0,
        weight=0.0,
        maximum=0.0,
        quantity=0,
        tags=[],
        freshness_hours=0,
        duration_minutes=0,
        status=AdaptiveSyncRunMilestoneStatus.DRAFT,
    )


class AdaptiveSyncRunMilestoneRule(Protocol):
    """A rule a adaptive sync run milestone must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSyncRunMilestone) -> list[str]: ...


@dataclass
class AdaptiveSyncRunMilestoneQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSyncRunMilestone) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSyncRunMilestoneFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSyncRunMilestone) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSyncRunMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveSyncRunMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSyncRunMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveSyncRunMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveSyncRunMilestoneNotesLengthRule:
    max_length: int

    def check(self, item: AdaptiveSyncRunMilestone) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSyncRunMilestoneWeightRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSyncRunMilestone) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSyncRunMilestoneValidator:
    """Runs every rule of a adaptive sync run milestone."""

    rules: list[AdaptiveSyncRunMilestoneRule]

    def validate(self, item: AdaptiveSyncRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSyncRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSyncRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_sync_run_milestone_validator() -> AdaptiveSyncRunMilestoneValidator:
    return AdaptiveSyncRunMilestoneValidator(
        rules=[AdaptiveSyncRunMilestoneQuantityRangeRule(min=32, max=1000), AdaptiveSyncRunMilestoneFloorValueRangeRule(min=5.3, max=1004.5), AdaptiveSyncRunMilestoneCodeLengthRule(max_length=1000), AdaptiveSyncRunMilestoneCodePrefixRule(prefix="Q"), AdaptiveSyncRunMilestoneNotesLengthRule(max_length=1000), AdaptiveSyncRunMilestoneWeightRangeRule(min=5.5, max=1431.2)],
    )


class AdaptiveSyncRunMilestoneStore(Protocol):
    """Keeps adaptive sync run milestones by code."""

    def find(self, code: str) -> AdaptiveSyncRunMilestone | None: ...

    def save(self, item: AdaptiveSyncRunMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSyncRunMilestone]: ...


@dataclass
class MemoryAdaptiveSyncRunMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSyncRunMilestone]
    order: list[str]

    def find(self, code: str) -> AdaptiveSyncRunMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSyncRunMilestone) -> None:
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

    def list(self) -> list[AdaptiveSyncRunMilestone]:
        out: list[AdaptiveSyncRunMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_sync_run_milestone_store() -> AdaptiveSyncRunMilestoneStore:
    return MemoryAdaptiveSyncRunMilestoneStore(items={}, order=[])


@dataclass
class CachedAdaptiveSyncRunMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSyncRunMilestoneStore
    entries: dict[str, AdaptiveSyncRunMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSyncRunMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSyncRunMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSyncRunMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSyncRunMilestone]:
        return self.inner.list()


def new_cached_adaptive_sync_run_milestone_store(
    inner: MemoryAdaptiveSyncRunMilestoneStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSyncRunMilestoneStore:
    return CachedAdaptiveSyncRunMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSyncRunMilestoneQuery:
    """Selects adaptive sync run milestones. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSyncRunMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSyncRunMilestone]) -> list[AdaptiveSyncRunMilestone]:
        matched: list[AdaptiveSyncRunMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_sync_run_milestones(
    store: AdaptiveSyncRunMilestoneStore,
    query: AdaptiveSyncRunMilestoneQuery,
) -> list[AdaptiveSyncRunMilestone]:
    return query.apply(store.list())


class AdaptiveSyncRunMilestoneAdjuster(Protocol):
    """One step of the adaptive sync run milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSyncRunMilestone, value: float) -> float: ...


@dataclass
class MinimumAdaptiveSyncRunMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveSyncRunMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveSyncRunMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveSyncRunMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveSyncRunMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveSyncRunMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveSyncRunMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveSyncRunMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveSyncRunMilestoneEngine:
    """Runs the adaptive sync run milestone steps in order and keeps a trace of each."""

    steps: list[AdaptiveSyncRunMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveSyncRunMilestone) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveSyncRunMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_sync_run_milestone_engine() -> AdaptiveSyncRunMilestoneEngine:
    return AdaptiveSyncRunMilestoneEngine(
        steps=[MinimumAdaptiveSyncRunMilestoneAdjuster(minimum=5.9), RoundingAdaptiveSyncRunMilestoneAdjuster(step=0.5), PercentAdaptiveSyncRunMilestoneAdjuster(percent=4.3), CapAdaptiveSyncRunMilestoneAdjuster(cap=30440.0)],
        trace=[],
        floor=3.1,
        ceiling=22727.9,
    )


@dataclass
class AdaptiveSyncRunMilestoneView:
    """How screens and exports show a adaptive sync run milestone."""

    code_text: str
    name: str
    notes: str
    country_text: str
    floor_value: str
    weight: str
    maximum_text: str
    quantity: str
    freshness_hours: str
    duration_minutes_text: str
    status_label: str


def to_adaptive_sync_run_milestone_view(item: AdaptiveSyncRunMilestone) -> AdaptiveSyncRunMilestoneView:
    return AdaptiveSyncRunMilestoneView(
        code_text=truncate(item.code, 120),
        name=item.name,
        notes=item.notes,
        country_text=item.country,
        floor_value=format(item.floor_value, ".2f"),
        weight=format(item.weight, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        quantity=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_sync_run_milestone_views(
    items: list[AdaptiveSyncRunMilestone],
) -> list[AdaptiveSyncRunMilestoneView]:
    views: list[AdaptiveSyncRunMilestoneView] = []
    for item in items:
        views.append(to_adaptive_sync_run_milestone_view(item))
    return views


def sum_adaptive_sync_run_milestone_view(view: AdaptiveSyncRunMilestoneView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_weight = float(view.weight)
    parsed_maximum = float(view.maximum_text)
    return parsed_floor_value + parsed_weight + parsed_maximum


@dataclass
class AdaptiveSyncRunMilestoneService:
    """Moves adaptive sync run milestones through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSyncRunMilestoneStore
    validator: AdaptiveSyncRunMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveSyncRunMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive sync run milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSyncRunMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive sync run milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSyncRunMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive sync run milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_sync_run_milestone_service(
    store: AdaptiveSyncRunMilestoneStore,
    clock: Clock,
) -> AdaptiveSyncRunMilestoneService:
    return AdaptiveSyncRunMilestoneService(
        store=store,
        validator=default_adaptive_sync_run_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_sync_run_milestone_engine(),
    )


def adaptive_sync_run_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_sync_run_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64604.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64604.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_sync_run_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-sync-run-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_sync_run_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
