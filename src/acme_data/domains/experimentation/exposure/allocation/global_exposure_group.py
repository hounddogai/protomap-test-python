"""Global exposure groups: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalExposureGroupStatus(StrEnum):
    """Where a global exposure group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalExposureGroup:
    """The record of a global exposure group and its current status."""

    code: str
    name: str
    contact_email: str
    archived: bool
    capacity: int
    partition: str
    owner_team: str
    expires_at: int
    channel: str
    created_at: int
    priority: int
    status: GlobalExposureGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExposureGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalExposureGroupStatus) -> bool:
        match self.status:
            case GlobalExposureGroupStatus.DRAFT:
                match next_:
                    case GlobalExposureGroupStatus.PENDING | GlobalExposureGroupStatus.SUSPENDED:
                        return True
                return False
            case GlobalExposureGroupStatus.PENDING:
                match next_:
                    case GlobalExposureGroupStatus.CLOSED:
                        return True
                return False
            case GlobalExposureGroupStatus.ACTIVE:
                return next_ == GlobalExposureGroupStatus.SUSPENDED or next_ == GlobalExposureGroupStatus.CLOSED
            case GlobalExposureGroupStatus.SUSPENDED:
                match next_:
                    case GlobalExposureGroupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExposureGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global exposure group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'global exposure group'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.priority) + float(self.capacity), 2)

    def copy(self) -> GlobalExposureGroup:
        return GlobalExposureGroup(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            archived=self.archived,
            capacity=self.capacity,
            partition=self.partition,
            owner_team=self.owner_team,
            expires_at=self.expires_at,
            channel=self.channel,
            created_at=self.created_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_exposure_group(code: str, name: str) -> GlobalExposureGroup:
    """Starts a global exposure group in status draft."""
    return GlobalExposureGroup(
        code=code,
        name=name,
        contact_email="",
        archived=False,
        capacity=0,
        partition="",
        owner_team="",
        expires_at=0,
        channel="",
        created_at=0,
        priority=0,
        status=GlobalExposureGroupStatus.DRAFT,
    )


class GlobalExposureGroupRule(Protocol):
    """A rule a global exposure group must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExposureGroup) -> list[str]: ...


@dataclass
class GlobalExposureGroupCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExposureGroup) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class GlobalExposureGroupArchivedGuardRule:
    limit: int

    def check(self, item: GlobalExposureGroup) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalExposureGroupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExposureGroup) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class GlobalExposureGroupExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExposureGroup) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalExposureGroupValidator:
    """Runs every rule of a global exposure group."""

    rules: list[GlobalExposureGroupRule]

    def validate(self, item: GlobalExposureGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalExposureGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExposureGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_exposure_group_validator() -> GlobalExposureGroupValidator:
    return GlobalExposureGroupValidator(
        rules=[GlobalExposureGroupCreatedAtRangeRule(min=16, max=86400), GlobalExposureGroupArchivedGuardRule(limit=3600), GlobalExposureGroupPriorityRangeRule(min=120, max=86400), GlobalExposureGroupExpiresAtRangeRule(min=80, max=1000)],
    )


class GlobalExposureGroupStore(Protocol):
    """Keeps global exposure groups by code."""

    def find(self, code: str) -> GlobalExposureGroup | None: ...

    def save(self, item: GlobalExposureGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExposureGroup]: ...


@dataclass
class MemoryGlobalExposureGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExposureGroup]
    order: list[str]

    def find(self, code: str) -> GlobalExposureGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExposureGroup) -> None:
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

    def list(self) -> list[GlobalExposureGroup]:
        out: list[GlobalExposureGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_exposure_group_store() -> GlobalExposureGroupStore:
    return MemoryGlobalExposureGroupStore(items={}, order=[])


@dataclass
class CachedGlobalExposureGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExposureGroupStore
    entries: dict[str, GlobalExposureGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExposureGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExposureGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExposureGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExposureGroup]:
        return self.inner.list()


def new_cached_global_exposure_group_store(
    inner: MemoryGlobalExposureGroupStore,
    ttl: int,
    clock: Clock,
) -> GlobalExposureGroupStore:
    return CachedGlobalExposureGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExposureGroupQuery:
    """Selects global exposure groups. Empty fields match all."""

    owner_team: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExposureGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExposureGroup]) -> list[GlobalExposureGroup]:
        matched: list[GlobalExposureGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_exposure_groups(
    store: GlobalExposureGroupStore,
    query: GlobalExposureGroupQuery,
) -> list[GlobalExposureGroup]:
    return query.apply(store.list())


class GlobalExposureGroupStep(Protocol):
    """One step of the global exposure group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExposureGroup, value: float) -> float: ...


@dataclass
class CapGlobalExposureGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExposureGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalExposureGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalExposureGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalExposureGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalExposureGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalExposureGroupCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: GlobalExposureGroup, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingGlobalExposureGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalExposureGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalExposureGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalExposureGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalExposureGroupEngine:
    """Runs the global exposure group steps in order and keeps a trace of each."""

    steps: list[GlobalExposureGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalExposureGroup) -> float:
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

    def evaluate_all(self, items: list[GlobalExposureGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_exposure_group_engine(flags: Registry) -> GlobalExposureGroupEngine:
    return GlobalExposureGroupEngine(
        steps=[CapGlobalExposureGroupAdjuster(cap=37781.0), FlaggedGlobalExposureGroupAdjuster(flags=flags, flag="global-exposure-group-tiered", percent=-3.9), MinimumGlobalExposureGroupAdjuster(minimum=28.6), GlobalExposureGroupCreatedAtOffsetAdjuster(weight=0.67), RoundingGlobalExposureGroupAdjuster(step=0.1), TieredGlobalExposureGroupAdjuster(bounds=[1031.0, 3965.0, 4294.0, 8963.0], rates=[0.99, 1.04, 1.14, 0.93])],
        trace=[],
        floor=0.7,
        ceiling=63488.7,
    )


@dataclass
class GlobalExposureGroupReport:
    """Totals of global exposure groups by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_global_exposure_group_report(
    title: str,
    items: list[GlobalExposureGroup],
    clock: Clock,
) -> GlobalExposureGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalExposureGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalExposureGroupService:
    """Moves global exposure groups through their life cycle and keeps a journal of what it did."""

    store: GlobalExposureGroupStore
    validator: GlobalExposureGroupValidator
    clock: Clock
    journal: list[str]
    engine: GlobalExposureGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global exposure group {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalExposureGroupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global exposure group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalExposureGroupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global exposure group {code} not found")
        result = self.engine.run(item)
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


def new_global_exposure_group_service(
    store: GlobalExposureGroupStore,
    clock: Clock,
    flags: Registry,
) -> GlobalExposureGroupService:
    return GlobalExposureGroupService(
        store=store,
        validator=default_global_exposure_group_validator(),
        clock=clock,
        journal=[],
        engine=default_global_exposure_group_engine(flags),
    )


def classify_global_exposure_group(score: float) -> str:
    """Names the band a global exposure group score falls in."""
    if score < 53.8:
        return "critical"
    if score < 57.6:
        return "medium"
    return "elevated"


def normalize_global_exposure_group_code(code: str) -> str:
    """Puts a global exposure group code in its canonical GEG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEG-"):
        return clean
    return f"GEG-{clean.replace(' ', '-')}"


def global_exposure_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def global_exposure_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
