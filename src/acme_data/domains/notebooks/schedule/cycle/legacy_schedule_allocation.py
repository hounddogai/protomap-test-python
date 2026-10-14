"""Legacy schedule allocations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyScheduleAllocationStatus(StrEnum):
    """Where a legacy schedule allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyScheduleAllocation:
    """One legacy schedule allocation, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    job_id: str
    owner_team: str
    amount: float
    locale: str
    floor_value: float
    status: LegacyScheduleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyScheduleAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyScheduleAllocationStatus) -> bool:
        match self.status:
            case LegacyScheduleAllocationStatus.PROPOSED:
                match next_:
                    case LegacyScheduleAllocationStatus.REJECTED:
                        return True
                return False
            case LegacyScheduleAllocationStatus.APPROVED:
                return next_ == LegacyScheduleAllocationStatus.REJECTED
            case LegacyScheduleAllocationStatus.REJECTED:
                match next_:
                    case LegacyScheduleAllocationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyScheduleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schedule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.amount + self.floor_value, 2)

    def copy(self) -> LegacyScheduleAllocation:
        return LegacyScheduleAllocation(
            code=self.code,
            title=self.title,
            source=self.source,
            job_id=self.job_id,
            owner_team=self.owner_team,
            amount=self.amount,
            locale=self.locale,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_schedule_allocation(code: str, title: str) -> LegacyScheduleAllocation:
    """Starts a legacy schedule allocation in status proposed."""
    return LegacyScheduleAllocation(
        code=code,
        title=title,
        source="",
        job_id="",
        owner_team="",
        amount=0.0,
        locale="",
        floor_value=0.0,
        status=LegacyScheduleAllocationStatus.PROPOSED,
    )


class LegacyScheduleAllocationRule(Protocol):
    """A rule a legacy schedule allocation must pass. Check returns its problems, or none."""

    def check(self, item: LegacyScheduleAllocation) -> list[str]: ...


@dataclass
class LegacyScheduleAllocationRequiredCodeRule:
    message: str

    def check(self, item: LegacyScheduleAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleAllocationRequiredJobIdRule:
    message: str

    def check(self, item: LegacyScheduleAllocation) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleAllocationRequiredTitleRule:
    message: str

    def check(self, item: LegacyScheduleAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleAllocationSourceLengthRule:
    max_length: int

    def check(self, item: LegacyScheduleAllocation) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyScheduleAllocationValidator:
    """Runs every rule of a legacy schedule allocation."""

    rules: list[LegacyScheduleAllocationRule]

    def validate(self, item: LegacyScheduleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyScheduleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyScheduleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schedule_allocation_validator() -> LegacyScheduleAllocationValidator:
    return LegacyScheduleAllocationValidator(
        rules=[LegacyScheduleAllocationRequiredCodeRule(message="legacy schedule allocation needs a value"), LegacyScheduleAllocationRequiredJobIdRule(message="legacy schedule allocation needs an entry"), LegacyScheduleAllocationRequiredTitleRule(message="legacy schedule allocation needs a value"), LegacyScheduleAllocationSourceLengthRule(max_length=120)],
    )


class LegacyScheduleAllocationStore(Protocol):
    """Keeps legacy schedule allocations by code."""

    def find(self, code: str) -> LegacyScheduleAllocation | None: ...

    def save(self, item: LegacyScheduleAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyScheduleAllocation]: ...


@dataclass
class MemoryLegacyScheduleAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyScheduleAllocation]
    order: list[str]

    def find(self, code: str) -> LegacyScheduleAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyScheduleAllocation) -> None:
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

    def list(self) -> list[LegacyScheduleAllocation]:
        out: list[LegacyScheduleAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schedule_allocation_store() -> LegacyScheduleAllocationStore:
    return MemoryLegacyScheduleAllocationStore(items={}, order=[])


@dataclass
class CachedLegacyScheduleAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyScheduleAllocationStore
    entries: dict[str, LegacyScheduleAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyScheduleAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyScheduleAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyScheduleAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyScheduleAllocation]:
        return self.inner.list()


def new_cached_legacy_schedule_allocation_store(
    inner: MemoryLegacyScheduleAllocationStore,
    ttl: int,
    clock: Clock,
) -> LegacyScheduleAllocationStore:
    return CachedLegacyScheduleAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyScheduleAllocationQuery:
    """Selects legacy schedule allocations. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyScheduleAllocation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyScheduleAllocation]) -> list[LegacyScheduleAllocation]:
        matched: list[LegacyScheduleAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schedule_allocations(
    store: LegacyScheduleAllocationStore,
    query: LegacyScheduleAllocationQuery,
) -> list[LegacyScheduleAllocation]:
    return query.apply(store.list())


class LegacyScheduleAllocationAdjuster(Protocol):
    """One step of the legacy schedule allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyScheduleAllocation, value: float) -> float: ...


@dataclass
class CapLegacyScheduleAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyScheduleAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyScheduleAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyScheduleAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyScheduleAllocationFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LegacyScheduleAllocation, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TieredLegacyScheduleAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyScheduleAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyScheduleAllocationEngine:
    """Runs the legacy schedule allocation steps in order and keeps a trace of each."""

    steps: list[LegacyScheduleAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyScheduleAllocation) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[LegacyScheduleAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_schedule_allocation_engine() -> LegacyScheduleAllocationEngine:
    return LegacyScheduleAllocationEngine(
        steps=[CapLegacyScheduleAllocationAdjuster(cap=6443.0), PercentLegacyScheduleAllocationAdjuster(percent=-8.3), LegacyScheduleAllocationFloorValueOffsetAdjuster(weight=0.74), TieredLegacyScheduleAllocationAdjuster(bounds=[1183.0, 3981.0, 6407.0], rates=[1.2, 0.81, 0.88])],
        trace=[],
        floor=4.0,
        ceiling=47629.3,
    )


@dataclass
class LegacyScheduleAllocationView:
    """How screens and exports show a legacy schedule allocation."""

    code: str
    title: str
    source: str
    job_id: str
    owner_team_text: str
    amount_text: str
    locale_text: str
    floor_value: str
    status_label: str


def to_legacy_schedule_allocation_view(item: LegacyScheduleAllocation) -> LegacyScheduleAllocationView:
    return LegacyScheduleAllocationView(
        code=item.code,
        title=truncate(item.title, 80),
        source=item.source,
        job_id=item.job_id,
        owner_team_text=truncate(item.owner_team, 40),
        amount_text=format(item.amount, ".2f"),
        locale_text=item.locale,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_schedule_allocation_views(
    items: list[LegacyScheduleAllocation],
) -> list[LegacyScheduleAllocationView]:
    views: list[LegacyScheduleAllocationView] = []
    for item in items:
        views.append(to_legacy_schedule_allocation_view(item))
    return views


def sum_legacy_schedule_allocation_view(view: LegacyScheduleAllocationView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_amount + parsed_floor_value


@dataclass
class LegacyScheduleAllocationCoordinator:
    """Moves legacy schedule allocations through their life cycle and keeps a journal of what it did."""

    store: LegacyScheduleAllocationStore
    validator: LegacyScheduleAllocationValidator
    clock: Clock
    journal: list[str]
    engine: LegacyScheduleAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schedule allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyScheduleAllocationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schedule allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyScheduleAllocationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schedule allocation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_schedule_allocation_coordinator(
    store: LegacyScheduleAllocationStore,
    clock: Clock,
) -> LegacyScheduleAllocationCoordinator:
    return LegacyScheduleAllocationCoordinator(
        store=store,
        validator=default_legacy_schedule_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_schedule_allocation_engine(),
    )


def legacy_schedule_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def legacy_schedule_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98196.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98196.0:
            break
        spent += amount
        accepted += 1
    return accepted
