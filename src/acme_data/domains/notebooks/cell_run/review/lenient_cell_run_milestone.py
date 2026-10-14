"""Lenient cell run milestones: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.batch.weighted_snapshot_profile import (
    WeightedSnapshotProfile,
    weighted_snapshot_profile_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientCellRunMilestoneStatus(StrEnum):
    """Where a lenient cell run milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientCellRunMilestone:
    """A lenient cell run milestone. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    category: str
    column: str
    margin: float
    attempts: int
    region: str
    grace_days: int
    status: LenientCellRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCellRunMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientCellRunMilestoneStatus) -> bool:
        match self.status:
            case LenientCellRunMilestoneStatus.OPEN:
                match next_:
                    case LenientCellRunMilestoneStatus.REOPENED | LenientCellRunMilestoneStatus.ARCHIVED:
                        return True
                return False
            case LenientCellRunMilestoneStatus.IN_REVIEW:
                match next_:
                    case LenientCellRunMilestoneStatus.RESOLVED | LenientCellRunMilestoneStatus.REOPENED:
                        return True
                return False
            case LenientCellRunMilestoneStatus.RESOLVED:
                return next_ == LenientCellRunMilestoneStatus.REOPENED or next_ == LenientCellRunMilestoneStatus.ARCHIVED
            case LenientCellRunMilestoneStatus.REOPENED:
                match next_:
                    case LenientCellRunMilestoneStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientCellRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cell run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(self.margin * float(self.ends_at), 2)

    def copy(self) -> LenientCellRunMilestone:
        return LenientCellRunMilestone(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            category=self.category,
            column=self.column,
            margin=self.margin,
            attempts=self.attempts,
            region=self.region,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_cell_run_milestone(code: str, name: str) -> LenientCellRunMilestone:
    """Starts a lenient cell run milestone in status open."""
    return LenientCellRunMilestone(
        code=code,
        name=name,
        ends_at=0,
        category="",
        column="",
        margin=0.0,
        attempts=0,
        region="",
        grace_days=0,
        status=LenientCellRunMilestoneStatus.OPEN,
    )


class LenientCellRunMilestoneRule(Protocol):
    """A rule a lenient cell run milestone must pass. Check returns its problems, or none."""

    def check(self, item: LenientCellRunMilestone) -> list[str]: ...


@dataclass
class LenientCellRunMilestoneNameLengthRule:
    max_length: int

    def check(self, item: LenientCellRunMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCellRunMilestoneMarginRangeRule:
    min: float
    max: float

    def check(self, item: LenientCellRunMilestone) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class LenientCellRunMilestoneColumnLengthRule:
    max_length: int

    def check(self, item: LenientCellRunMilestone) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCellRunMilestoneAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LenientCellRunMilestone) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LenientCellRunMilestoneRequiredCategoryRule:
    message: str

    def check(self, item: LenientCellRunMilestone) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCellRunMilestoneCategoryLengthRule:
    max_length: int

    def check(self, item: LenientCellRunMilestone) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCellRunMilestoneValidator:
    """Runs every rule of a lenient cell run milestone."""

    rules: list[LenientCellRunMilestoneRule]

    def validate(self, item: LenientCellRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCellRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCellRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cell_run_milestone_validator() -> LenientCellRunMilestoneValidator:
    return LenientCellRunMilestoneValidator(
        rules=[LenientCellRunMilestoneNameLengthRule(max_length=86400), LenientCellRunMilestoneMarginRangeRule(min=1.6, max=1105.3), LenientCellRunMilestoneColumnLengthRule(max_length=16), LenientCellRunMilestoneAttemptsRangeRule(min=120, max=255), LenientCellRunMilestoneRequiredCategoryRule(message="lenient cell run milestone needs an entry"), LenientCellRunMilestoneCategoryLengthRule(max_length=1000)],
    )


class LenientCellRunMilestoneStore(Protocol):
    """Keeps lenient cell run milestones by code."""

    def find(self, code: str) -> LenientCellRunMilestone | None: ...

    def save(self, item: LenientCellRunMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCellRunMilestone]: ...


@dataclass
class MemoryLenientCellRunMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCellRunMilestone]
    order: list[str]

    def find(self, code: str) -> LenientCellRunMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCellRunMilestone) -> None:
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

    def list(self) -> list[LenientCellRunMilestone]:
        out: list[LenientCellRunMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cell_run_milestone_store() -> LenientCellRunMilestoneStore:
    return MemoryLenientCellRunMilestoneStore(items={}, order=[])


@dataclass
class CachedLenientCellRunMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCellRunMilestoneStore
    entries: dict[str, LenientCellRunMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCellRunMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCellRunMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCellRunMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCellRunMilestone]:
        return self.inner.list()


def new_cached_lenient_cell_run_milestone_store(
    inner: MemoryLenientCellRunMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LenientCellRunMilestoneStore:
    return CachedLenientCellRunMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCellRunMilestoneQuery:
    """Selects lenient cell run milestones. Empty fields match all."""

    category: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCellRunMilestone) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCellRunMilestone]) -> list[LenientCellRunMilestone]:
        matched: list[LenientCellRunMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cell_run_milestones(
    store: LenientCellRunMilestoneStore,
    query: LenientCellRunMilestoneQuery,
) -> list[LenientCellRunMilestone]:
    return query.apply(store.list())


class LenientCellRunMilestoneFactor(Protocol):
    """One step of the lenient cell run milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCellRunMilestone, value: float) -> float: ...


@dataclass
class LenientCellRunMilestoneEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LenientCellRunMilestone, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FlaggedLenientCellRunMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientCellRunMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientCellRunMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientCellRunMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientCellRunMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientCellRunMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientCellRunMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientCellRunMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientCellRunMilestoneEngine:
    """Runs the lenient cell run milestone steps in order and keeps a trace of each."""

    steps: list[LenientCellRunMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientCellRunMilestone) -> float:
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

    def evaluate_all(self, items: list[LenientCellRunMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_cell_run_milestone_engine(flags: Registry) -> LenientCellRunMilestoneEngine:
    return LenientCellRunMilestoneEngine(
        steps=[LenientCellRunMilestoneEndsAtOffsetAdjuster(weight=0.54), FlaggedLenientCellRunMilestoneAdjuster(flags=flags, flag="lenient-cell-run-milestone-rolling", percent=7.0), PercentLenientCellRunMilestoneAdjuster(percent=-14.3), RoundingLenientCellRunMilestoneAdjuster(step=1.0), MinimumLenientCellRunMilestoneAdjuster(minimum=24.8)],
        trace=[],
        floor=4.6,
        ceiling=44852.5,
    )


@dataclass
class LenientCellRunMilestoneReport:
    """Totals of lenient cell run milestones by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_lenient_cell_run_milestone_report(
    title: str,
    items: list[LenientCellRunMilestone],
    clock: Clock,
) -> LenientCellRunMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientCellRunMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientCellRunMilestoneService:
    """Moves lenient cell run milestones through their life cycle and keeps a journal of what it did."""

    store: LenientCellRunMilestoneStore
    validator: LenientCellRunMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: LenientCellRunMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cell run milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCellRunMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cell run milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCellRunMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cell run milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_lenient_cell_run_milestone_service(
    store: LenientCellRunMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> LenientCellRunMilestoneService:
    return LenientCellRunMilestoneService(
        store=store,
        validator=default_lenient_cell_run_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_cell_run_milestone_engine(flags),
    )


def normalize_lenient_cell_run_milestone_code(code: str) -> str:
    """Puts a lenient cell run milestone code in its canonical LCRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRM-"):
        return clean
    return f"LCRM-{clean.replace(' ', '-')}"


def merge_lenient_cell_run_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_weighted_snapshot_profiles_for_milestone(items: list[WeightedSnapshotProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_cell_run_milestones_from_profile(
    items: list[WeightedSnapshotProfile],
) -> list[LenientCellRunMilestone]:
    out: list[LenientCellRunMilestone] = []
    for item in items:
        derived = new_lenient_cell_run_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_lenient_cell_run_milestone(item: LenientCellRunMilestone) -> float:
    return weighted_snapshot_profile_weight(2, True)
