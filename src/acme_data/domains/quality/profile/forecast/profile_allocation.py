"""Profile allocations: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileAllocationStatus(StrEnum):
    """Where a profile allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ProfileAllocation:
    """A profile allocation as the profile team keeps it."""

    code: str
    name: str
    unit: str
    freshness_hours: int
    attempts: int
    score: float
    status: ProfileAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ProfileAllocationStatus) -> bool:
        match self.status:
            case ProfileAllocationStatus.CREATED:
                return next_ == ProfileAllocationStatus.PUBLISHED or next_ == ProfileAllocationStatus.RETIRED
            case ProfileAllocationStatus.VALIDATED:
                match next_:
                    case ProfileAllocationStatus.PUBLISHED | ProfileAllocationStatus.RETIRED:
                        return True
                return False
            case ProfileAllocationStatus.PUBLISHED:
                return next_ == ProfileAllocationStatus.RETIRED
        return False

    def move_to(self, next_: ProfileAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(float(self.freshness_hours) + self.score, 2)

    def copy(self) -> ProfileAllocation:
        return ProfileAllocation(
            code=self.code,
            name=self.name,
            unit=self.unit,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_profile_allocation(code: str, name: str) -> ProfileAllocation:
    """Starts a profile allocation in status created."""
    return ProfileAllocation(
        code=code,
        name=name,
        unit="",
        freshness_hours=0,
        attempts=0,
        score=0.0,
        status=ProfileAllocationStatus.CREATED,
    )


class ProfileAllocationRule(Protocol):
    """A rule a profile allocation must pass. Check returns its problems, or none."""

    def check(self, item: ProfileAllocation) -> list[str]: ...


@dataclass
class ProfileAllocationUnitLengthRule:
    max_length: int

    def check(self, item: ProfileAllocation) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAllocationAllowedUnitRule:
    allowed: list[str]

    def check(self, item: ProfileAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is out of range"]
        return []


@dataclass
class ProfileAllocationRequiredCodeRule:
    message: str

    def check(self, item: ProfileAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAllocationRequiredUnitRule:
    message: str

    def check(self, item: ProfileAllocation) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAllocationRequiredNameRule:
    message: str

    def check(self, item: ProfileAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAllocationValidator:
    """Runs every rule of a profile allocation."""

    rules: list[ProfileAllocationRule]

    def validate(self, item: ProfileAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_allocation_validator() -> ProfileAllocationValidator:
    return ProfileAllocationValidator(
        rules=[ProfileAllocationUnitLengthRule(max_length=80), ProfileAllocationAllowedUnitRule(allowed=[]), ProfileAllocationRequiredCodeRule(message="profile allocation needs an entry"), ProfileAllocationRequiredUnitRule(message="profile allocation needs this field"), ProfileAllocationRequiredNameRule(message="profile allocation needs an entry")],
    )


class ProfileAllocationStore(Protocol):
    """Keeps profile allocations by code."""

    def find(self, code: str) -> ProfileAllocation | None: ...

    def save(self, item: ProfileAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileAllocation]: ...


@dataclass
class MemoryProfileAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileAllocation]
    order: list[str]

    def find(self, code: str) -> ProfileAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileAllocation) -> None:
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

    def list(self) -> list[ProfileAllocation]:
        out: list[ProfileAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_allocation_store() -> ProfileAllocationStore:
    return MemoryProfileAllocationStore(items={}, order=[])


@dataclass
class CachedProfileAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileAllocationStore
    entries: dict[str, ProfileAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileAllocation]:
        return self.inner.list()


def new_cached_profile_allocation_store(
    inner: MemoryProfileAllocationStore,
    ttl: int,
    clock: Clock,
) -> ProfileAllocationStore:
    return CachedProfileAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileAllocationQuery:
    """Selects profile allocations. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileAllocation]) -> list[ProfileAllocation]:
        matched: list[ProfileAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_allocations(
    store: ProfileAllocationStore,
    query: ProfileAllocationQuery,
) -> list[ProfileAllocation]:
    return query.apply(store.list())


class ProfileAllocationStep(Protocol):
    """One step of the profile allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileAllocation, value: float) -> float: ...


@dataclass
class UnitProfileAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ProfileAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumProfileAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedProfileAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentProfileAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingProfileAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ProfileAllocationEngine:
    """Runs the profile allocation steps in order and keeps a trace of each."""

    steps: list[ProfileAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ProfileAllocation) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ProfileAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_profile_allocation_engine(flags: Registry) -> ProfileAllocationEngine:
    return ProfileAllocationEngine(
        steps=[UnitProfileAllocationAdjuster(factors={"central": 1.34}), MinimumProfileAllocationAdjuster(minimum=30.7), FlaggedProfileAllocationAdjuster(flags=flags, flag="profile-allocation-regional", percent=0.5), PercentProfileAllocationAdjuster(percent=-1.5), RoundingProfileAllocationAdjuster(step=0.05)],
        trace=[],
        floor=1.0,
        ceiling=33422.8,
    )


@dataclass
class ProfileAllocationView:
    """How screens and exports show a profile allocation."""

    code_text: str
    name: str
    unit_text: str
    freshness_hours: str
    attempts_text: str
    score: str
    status_label: str


def to_profile_allocation_view(item: ProfileAllocation) -> ProfileAllocationView:
    return ProfileAllocationView(
        code_text=item.code,
        name=item.name,
        unit_text=truncate(item.unit, 64),
        freshness_hours=str(item.freshness_hours),
        attempts_text=str(item.attempts),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_allocation_views(items: list[ProfileAllocation]) -> list[ProfileAllocationView]:
    views: list[ProfileAllocationView] = []
    for item in items:
        views.append(to_profile_allocation_view(item))
    return views


def sum_profile_allocation_view(view: ProfileAllocationView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_attempts = int(view.attempts_text)
    parsed_score = float(view.score)
    return float(parsed_freshness_hours) + float(parsed_attempts) + parsed_score


@dataclass
class ProfileAllocationReport:
    """Totals of profile allocations by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_profile_allocation_report(
    title: str,
    items: list[ProfileAllocation],
    clock: Clock,
) -> ProfileAllocationReport:
    groups: dict[str, list[ProfileAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ProfileAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ProfileAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileAllocationWorkflow:
    """Moves profile allocations through their life cycle and keeps a journal of what it did."""

    store: ProfileAllocationStore
    validator: ProfileAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ProfileAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileAllocationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileAllocationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile allocation {code} not found")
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


def new_profile_allocation_workflow(
    store: ProfileAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ProfileAllocationWorkflow:
    return ProfileAllocationWorkflow(
        store=store,
        validator=default_profile_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_allocation_engine(flags),
    )


def profile_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def profile_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
