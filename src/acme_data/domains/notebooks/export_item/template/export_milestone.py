"""Export milestones: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.profile.regional_cell_run_profile import (
    RegionalCellRunProfile,
    regional_cell_run_profile_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportMilestoneStatus(StrEnum):
    """Where a export milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExportMilestone:
    """One export milestone, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    locale: str
    column: str
    expires_at: int
    capacity: int
    timezone: str
    bytes_scanned: int
    status: ExportMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExportMilestoneStatus) -> bool:
        match self.status:
            case ExportMilestoneStatus.PLANNED:
                match next_:
                    case ExportMilestoneStatus.SCHEDULED | ExportMilestoneStatus.CANCELLED:
                        return True
                return False
            case ExportMilestoneStatus.SCHEDULED:
                match next_:
                    case ExportMilestoneStatus.IN_PROGRESS | ExportMilestoneStatus.CANCELLED:
                        return True
                return False
            case ExportMilestoneStatus.IN_PROGRESS:
                return next_ == ExportMilestoneStatus.COMPLETED
            case ExportMilestoneStatus.COMPLETED:
                match next_:
                    case ExportMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(float(self.bytes_scanned) + float(self.capacity), 2)

    def copy(self) -> ExportMilestone:
        return ExportMilestone(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            locale=self.locale,
            column=self.column,
            expires_at=self.expires_at,
            capacity=self.capacity,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_export_milestone(code: str, title: str) -> ExportMilestone:
    """Starts a export milestone in status planned."""
    return ExportMilestone(
        code=code,
        title=title,
        owner_team="",
        locale="",
        column="",
        expires_at=0,
        capacity=0,
        timezone="",
        bytes_scanned=0,
        status=ExportMilestoneStatus.PLANNED,
    )


class ExportMilestoneRule(Protocol):
    """A rule a export milestone must pass. Check returns its problems, or none."""

    def check(self, item: ExportMilestone) -> list[str]: ...


@dataclass
class ExportMilestoneOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ExportMilestone) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: ExportMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportMilestoneExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExportMilestone) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ExportMilestoneRequiredTitleRule:
    message: str

    def check(self, item: ExportMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ExportMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportMilestoneCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ExportMilestone) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportMilestoneValidator:
    """Runs every rule of a export milestone."""

    rules: list[ExportMilestoneRule]

    def validate(self, item: ExportMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_milestone_validator() -> ExportMilestoneValidator:
    return ExportMilestoneValidator(
        rules=[ExportMilestoneOwnerTeamLengthRule(max_length=86400), ExportMilestoneCodeLengthRule(max_length=3600), ExportMilestoneExpiresAtRangeRule(min=120, max=3600), ExportMilestoneRequiredTitleRule(message="export milestone needs a value"), ExportMilestoneRequiredCodeRule(message="export milestone needs this field"), ExportMilestoneCapacityRangeRule(min=64, max=80)],
    )


class ExportMilestoneStore(Protocol):
    """Keeps export milestones by code."""

    def find(self, code: str) -> ExportMilestone | None: ...

    def save(self, item: ExportMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportMilestone]: ...


@dataclass
class MemoryExportMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportMilestone]
    order: list[str]

    def find(self, code: str) -> ExportMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportMilestone) -> None:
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

    def list(self) -> list[ExportMilestone]:
        out: list[ExportMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_milestone_store() -> ExportMilestoneStore:
    return MemoryExportMilestoneStore(items={}, order=[])


@dataclass
class CachedExportMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportMilestoneStore
    entries: dict[str, ExportMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportMilestone]:
        return self.inner.list()


def new_cached_export_milestone_store(
    inner: MemoryExportMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ExportMilestoneStore:
    return CachedExportMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportMilestoneQuery:
    """Selects export milestones. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportMilestone) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportMilestone]) -> list[ExportMilestone]:
        matched: list[ExportMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_milestones(store: ExportMilestoneStore, query: ExportMilestoneQuery) -> list[ExportMilestone]:
    return query.apply(store.list())


class ExportMilestoneStep(Protocol):
    """One step of the export milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportMilestone, value: float) -> float: ...


@dataclass
class PercentExportMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExportMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamExportMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ExportMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExportMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExportMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportMilestoneEngine:
    """Runs the export milestone steps in order and keeps a trace of each."""

    steps: list[ExportMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportMilestone) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[ExportMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_milestone_engine(flags: Registry) -> ExportMilestoneEngine:
    return ExportMilestoneEngine(
        steps=[PercentExportMilestoneAdjuster(percent=-19.9), MinimumExportMilestoneAdjuster(minimum=9.4), OwnerTeamExportMilestoneAdjuster(factors={"east": 1.21}), TieredExportMilestoneAdjuster(bounds=[2708.0, 3493.0], rates=[0.96, 0.86]), FlaggedExportMilestoneAdjuster(flags=flags, flag="export-milestone-legacy", percent=-6.1)],
        trace=[],
        floor=4.0,
        ceiling=97233.0,
    )


@dataclass
class ExportMilestoneReport:
    """Totals of export milestones by owner team."""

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


def build_export_milestone_report(title: str, items: list[ExportMilestone], clock: Clock) -> ExportMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExportMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportMilestoneCoordinator:
    """Moves export milestones through their life cycle and keeps a journal of what it did."""

    store: ExportMilestoneStore
    validator: ExportMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: ExportMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_export_milestone_coordinator(
    store: ExportMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> ExportMilestoneCoordinator:
    return ExportMilestoneCoordinator(
        store=store,
        validator=default_export_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_export_milestone_engine(flags),
    )


def export_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def export_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_regional_cell_run_profiles_for_milestone(items: list[RegionalCellRunProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_export_milestones_from_profile(items: list[RegionalCellRunProfile]) -> list[ExportMilestone]:
    out: list[ExportMilestone] = []
    for item in items:
        derived = new_export_milestone(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_export_milestone(item: ExportMilestone) -> str:
    return regional_cell_run_profile_bucket(item.adjusted_load())
