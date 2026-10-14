"""Strict view milestones: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StrictViewMilestoneStatus(StrEnum):
    """Where a strict view milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictViewMilestone:
    """The record of a strict view milestone and its current status."""

    code: str
    label: str
    summary: str
    notes: str
    name: str
    currency: str
    row_count: int
    owner_team: str
    batch_size: int
    status: StrictViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictViewMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictViewMilestoneStatus) -> bool:
        match self.status:
            case StrictViewMilestoneStatus.DRAFT:
                match next_:
                    case StrictViewMilestoneStatus.PENDING:
                        return True
                return False
            case StrictViewMilestoneStatus.PENDING:
                return next_ == StrictViewMilestoneStatus.SUSPENDED
            case StrictViewMilestoneStatus.ACTIVE:
                return next_ == StrictViewMilestoneStatus.CLOSED
            case StrictViewMilestoneStatus.SUSPENDED:
                return next_ == StrictViewMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: StrictViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.batch_size) + float(self.row_count), 2)

    def copy(self) -> StrictViewMilestone:
        return StrictViewMilestone(
            code=self.code,
            label=self.label,
            summary=self.summary,
            notes=self.notes,
            name=self.name,
            currency=self.currency,
            row_count=self.row_count,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_view_milestone(code: str, label: str) -> StrictViewMilestone:
    """Starts a strict view milestone in status draft."""
    return StrictViewMilestone(
        code=code,
        label=label,
        summary="",
        notes="",
        name="",
        currency="",
        row_count=0,
        owner_team="",
        batch_size=0,
        status=StrictViewMilestoneStatus.DRAFT,
    )


class StrictViewMilestoneRule(Protocol):
    """A rule a strict view milestone must pass. Check returns its problems, or none."""

    def check(self, item: StrictViewMilestone) -> list[str]: ...


@dataclass
class StrictViewMilestoneBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: StrictViewMilestone) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictViewMilestoneRowCountRangeRule:
    min: int
    max: int

    def check(self, item: StrictViewMilestone) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictViewMilestoneRequiredLabelRule:
    message: str

    def check(self, item: StrictViewMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictViewMilestoneValidator:
    """Runs every rule of a strict view milestone."""

    rules: list[StrictViewMilestoneRule]

    def validate(self, item: StrictViewMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictViewMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictViewMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_view_milestone_validator() -> StrictViewMilestoneValidator:
    return StrictViewMilestoneValidator(
        rules=[StrictViewMilestoneBatchSizeRangeRule(min=1000, max=86400), StrictViewMilestoneRowCountRangeRule(min=32, max=3600), StrictViewMilestoneRequiredLabelRule(message="strict view milestone needs a value")],
    )


class StrictViewMilestoneStore(Protocol):
    """Keeps strict view milestones by code."""

    def find(self, code: str) -> StrictViewMilestone | None: ...

    def save(self, item: StrictViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictViewMilestone]: ...


@dataclass
class MemoryStrictViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictViewMilestone]
    order: list[str]

    def find(self, code: str) -> StrictViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictViewMilestone) -> None:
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

    def list(self) -> list[StrictViewMilestone]:
        out: list[StrictViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_view_milestone_store() -> StrictViewMilestoneStore:
    return MemoryStrictViewMilestoneStore(items={}, order=[])


@dataclass
class CachedStrictViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictViewMilestoneStore
    entries: dict[str, StrictViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictViewMilestone]:
        return self.inner.list()


def new_cached_strict_view_milestone_store(
    inner: MemoryStrictViewMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StrictViewMilestoneStore:
    return CachedStrictViewMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictViewMilestoneQuery:
    """Selects strict view milestones. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictViewMilestone) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictViewMilestone]) -> list[StrictViewMilestone]:
        matched: list[StrictViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_view_milestones(
    store: StrictViewMilestoneStore,
    query: StrictViewMilestoneQuery,
) -> list[StrictViewMilestone]:
    return query.apply(store.list())


class StrictViewMilestoneAdjuster(Protocol):
    """One step of the strict view milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictViewMilestone, value: float) -> float: ...


@dataclass
class OwnerTeamStrictViewMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: StrictViewMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictViewMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictViewMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictViewMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictViewMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictViewMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictViewMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictViewMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictViewMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictViewMilestoneEngine:
    """Runs the strict view milestone steps in order and keeps a trace of each."""

    steps: list[StrictViewMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictViewMilestone) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[StrictViewMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_view_milestone_engine(flags: Registry) -> StrictViewMilestoneEngine:
    return StrictViewMilestoneEngine(
        steps=[OwnerTeamStrictViewMilestoneAdjuster(factors={"online": 1.22, "south": 1.1, "north": 0.83}), PercentStrictViewMilestoneAdjuster(percent=1.0), RoundingStrictViewMilestoneAdjuster(step=0.5), FlaggedStrictViewMilestoneAdjuster(flags=flags, flag="strict-view-milestone-manual", percent=9.5), CapStrictViewMilestoneAdjuster(cap=47311.0)],
        trace=[],
        floor=0.4,
        ceiling=89763.1,
    )


@dataclass
class StrictViewMilestoneWorkflow:
    """Moves strict view milestones through their life cycle and keeps a journal of what it did."""

    store: StrictViewMilestoneStore
    validator: StrictViewMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: StrictViewMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict view milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictViewMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict view milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictViewMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict view milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_strict_view_milestone_workflow(
    store: StrictViewMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> StrictViewMilestoneWorkflow:
    return StrictViewMilestoneWorkflow(
        store=store,
        validator=default_strict_view_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_view_milestone_engine(flags),
    )


def strict_view_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_strict_view_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_view_milestone(score: float) -> str:
    """Names the band a strict view milestone score falls in."""
    if score < 71.2:
        return "high"
    if score < 75.0:
        return "low"
    if score < 85.0:
        return "elevated"
    return "minimal"
