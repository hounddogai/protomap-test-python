"""Manual training run allocations: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualTrainingRunAllocationStatus(StrEnum):
    """Where a manual training run allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualTrainingRunAllocation:
    """The record of a manual training run allocation and its current status."""

    code: str
    name: str
    phone: str
    sample_rate: float
    country: str
    drift: float
    archived: bool
    partition: str
    active: bool
    notes: str
    grace_days: int
    status: ManualTrainingRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTrainingRunAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualTrainingRunAllocationStatus) -> bool:
        match self.status:
            case ManualTrainingRunAllocationStatus.OPEN:
                match next_:
                    case ManualTrainingRunAllocationStatus.RESOLVED | ManualTrainingRunAllocationStatus.ARCHIVED:
                        return True
                return False
            case ManualTrainingRunAllocationStatus.IN_REVIEW:
                match next_:
                    case ManualTrainingRunAllocationStatus.RESOLVED:
                        return True
                return False
            case ManualTrainingRunAllocationStatus.RESOLVED:
                return next_ == ManualTrainingRunAllocationStatus.ARCHIVED
            case ManualTrainingRunAllocationStatus.REOPENED:
                match next_:
                    case ManualTrainingRunAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualTrainingRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual training run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.drift + self.sample_rate, 2)

    def copy(self) -> ManualTrainingRunAllocation:
        return ManualTrainingRunAllocation(
            code=self.code,
            name=self.name,
            phone=self.phone,
            sample_rate=self.sample_rate,
            country=self.country,
            drift=self.drift,
            archived=self.archived,
            partition=self.partition,
            active=self.active,
            notes=self.notes,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_training_run_allocation(code: str, name: str) -> ManualTrainingRunAllocation:
    """Starts a manual training run allocation in status open."""
    return ManualTrainingRunAllocation(
        code=code,
        name=name,
        phone="",
        sample_rate=0.0,
        country="",
        drift=0.0,
        archived=False,
        partition="",
        active=False,
        notes="",
        grace_days=0,
        status=ManualTrainingRunAllocationStatus.OPEN,
    )


class ManualTrainingRunAllocationRule(Protocol):
    """A rule a manual training run allocation must pass. Check returns its problems, or none."""

    def check(self, item: ManualTrainingRunAllocation) -> list[str]: ...


@dataclass
class ManualTrainingRunAllocationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualTrainingRunAllocation) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTrainingRunAllocationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualTrainingRunAllocation) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ManualTrainingRunAllocationPhoneLengthRule:
    max_length: int

    def check(self, item: ManualTrainingRunAllocation) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTrainingRunAllocationValidator:
    """Runs every rule of a manual training run allocation."""

    rules: list[ManualTrainingRunAllocationRule]

    def validate(self, item: ManualTrainingRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualTrainingRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTrainingRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_training_run_allocation_validator() -> ManualTrainingRunAllocationValidator:
    return ManualTrainingRunAllocationValidator(
        rules=[ManualTrainingRunAllocationSampleRateRangeRule(min=1.3, max=583.5), ManualTrainingRunAllocationGraceDaysRangeRule(min=64, max=120), ManualTrainingRunAllocationPhoneLengthRule(max_length=3600)],
    )


class ManualTrainingRunAllocationStore(Protocol):
    """Keeps manual training run allocations by code."""

    def find(self, code: str) -> ManualTrainingRunAllocation | None: ...

    def save(self, item: ManualTrainingRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTrainingRunAllocation]: ...


@dataclass
class MemoryManualTrainingRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTrainingRunAllocation]
    order: list[str]

    def find(self, code: str) -> ManualTrainingRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTrainingRunAllocation) -> None:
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

    def list(self) -> list[ManualTrainingRunAllocation]:
        out: list[ManualTrainingRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_training_run_allocation_store() -> ManualTrainingRunAllocationStore:
    return MemoryManualTrainingRunAllocationStore(items={}, order=[])


@dataclass
class CachedManualTrainingRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTrainingRunAllocationStore
    entries: dict[str, ManualTrainingRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTrainingRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTrainingRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTrainingRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTrainingRunAllocation]:
        return self.inner.list()


def new_cached_manual_training_run_allocation_store(
    inner: MemoryManualTrainingRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> ManualTrainingRunAllocationStore:
    return CachedManualTrainingRunAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTrainingRunAllocationQuery:
    """Selects manual training run allocations. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTrainingRunAllocation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTrainingRunAllocation]) -> list[ManualTrainingRunAllocation]:
        matched: list[ManualTrainingRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_training_run_allocations(
    store: ManualTrainingRunAllocationStore,
    query: ManualTrainingRunAllocationQuery,
) -> list[ManualTrainingRunAllocation]:
    return query.apply(store.list())


class ManualTrainingRunAllocationStep(Protocol):
    """One step of the manual training run allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTrainingRunAllocation, value: float) -> float: ...


@dataclass
class CountryManualTrainingRunAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ManualTrainingRunAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualTrainingRunAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualTrainingRunAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualTrainingRunAllocationSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ManualTrainingRunAllocation, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PercentManualTrainingRunAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualTrainingRunAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualTrainingRunAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualTrainingRunAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualTrainingRunAllocationEngine:
    """Runs the manual training run allocation steps in order and keeps a trace of each."""

    steps: list[ManualTrainingRunAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualTrainingRunAllocation) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualTrainingRunAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_training_run_allocation_engine() -> ManualTrainingRunAllocationEngine:
    return ManualTrainingRunAllocationEngine(
        steps=[CountryManualTrainingRunAllocationAdjuster(factors={"online": 1.04}), MinimumManualTrainingRunAllocationAdjuster(minimum=18.3), ManualTrainingRunAllocationSampleRateOffsetAdjuster(weight=1.06), PercentManualTrainingRunAllocationAdjuster(percent=-20.0), RoundingManualTrainingRunAllocationAdjuster(step=0.05)],
        trace=[],
        floor=0.7,
        ceiling=92187.7,
    )


@dataclass
class ManualTrainingRunAllocationView:
    """How screens and exports show a manual training run allocation."""

    code: str
    name: str
    phone: str
    sample_rate_text: str
    country_text: str
    drift: str
    archived_text: str
    partition: str
    active: str
    notes: str
    grace_days: str
    status_label: str


def to_manual_training_run_allocation_view(item: ManualTrainingRunAllocation) -> ManualTrainingRunAllocationView:
    return ManualTrainingRunAllocationView(
        code=item.code,
        name=truncate(item.name, 40),
        phone=item.phone,
        sample_rate_text=format(item.sample_rate, ".2f"),
        country_text=item.country,
        drift=format(item.drift, ".2f"),
        archived_text=f"{item.archived}",
        partition=item.partition,
        active=f"{item.active}",
        notes=item.notes,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_manual_training_run_allocation_views(
    items: list[ManualTrainingRunAllocation],
) -> list[ManualTrainingRunAllocationView]:
    views: list[ManualTrainingRunAllocationView] = []
    for item in items:
        views.append(to_manual_training_run_allocation_view(item))
    return views


def sum_manual_training_run_allocation_view(view: ManualTrainingRunAllocationView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_drift = float(view.drift)
    parsed_grace_days = int(view.grace_days)
    return parsed_sample_rate + parsed_drift + float(parsed_grace_days)


@dataclass
class ManualTrainingRunAllocationManager:
    """Moves manual training run allocations through their life cycle and keeps a journal of what it did."""

    store: ManualTrainingRunAllocationStore
    validator: ManualTrainingRunAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ManualTrainingRunAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual training run allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualTrainingRunAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual training run allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualTrainingRunAllocationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual training run allocation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_training_run_allocation_manager(
    store: ManualTrainingRunAllocationStore,
    clock: Clock,
) -> ManualTrainingRunAllocationManager:
    return ManualTrainingRunAllocationManager(
        store=store,
        validator=default_manual_training_run_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_training_run_allocation_engine(),
    )


def probe_manual_training_run_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-training-run-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_training_run_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
