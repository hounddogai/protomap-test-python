"""Seasonal rollback targets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SeasonalRollbackTargetStatus(StrEnum):
    """Where a seasonal rollback target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalRollbackTarget:
    """One seasonal rollback target, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    notes: str
    capacity: int
    status: SeasonalRollbackTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalRollbackTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalRollbackTargetStatus) -> bool:
        match self.status:
            case SeasonalRollbackTargetStatus.OPEN:
                return next_ == SeasonalRollbackTargetStatus.IN_REVIEW
            case SeasonalRollbackTargetStatus.IN_REVIEW:
                return next_ == SeasonalRollbackTargetStatus.RESOLVED
            case SeasonalRollbackTargetStatus.RESOLVED:
                match next_:
                    case SeasonalRollbackTargetStatus.ARCHIVED:
                        return True
                return False
            case SeasonalRollbackTargetStatus.REOPENED:
                match next_:
                    case SeasonalRollbackTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalRollbackTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal rollback target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) * float(self.capacity), 2)

    def copy(self) -> SeasonalRollbackTarget:
        return SeasonalRollbackTarget(
            code=self.code,
            label=self.label,
            retries=self.retries,
            notes=self.notes,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_rollback_target(code: str, label: str) -> SeasonalRollbackTarget:
    """Starts a seasonal rollback target in status open."""
    return SeasonalRollbackTarget(
        code=code,
        label=label,
        retries=0,
        notes="",
        capacity=0,
        status=SeasonalRollbackTargetStatus.OPEN,
    )


class SeasonalRollbackTargetRule(Protocol):
    """A rule a seasonal rollback target must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalRollbackTarget) -> list[str]: ...


@dataclass
class SeasonalRollbackTargetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalRollbackTarget) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class SeasonalRollbackTargetNotesLengthRule:
    max_length: int

    def check(self, item: SeasonalRollbackTarget) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalRollbackTargetRequiredLabelRule:
    message: str

    def check(self, item: SeasonalRollbackTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRollbackTargetRequiredNotesRule:
    message: str

    def check(self, item: SeasonalRollbackTarget) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRollbackTargetValidator:
    """Runs every rule of a seasonal rollback target."""

    rules: list[SeasonalRollbackTargetRule]

    def validate(self, item: SeasonalRollbackTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalRollbackTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalRollbackTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_rollback_target_validator() -> SeasonalRollbackTargetValidator:
    return SeasonalRollbackTargetValidator(
        rules=[SeasonalRollbackTargetCapacityRangeRule(min=1000, max=3600), SeasonalRollbackTargetNotesLengthRule(max_length=32), SeasonalRollbackTargetRequiredLabelRule(message="seasonal rollback target needs this field"), SeasonalRollbackTargetRequiredNotesRule(message="seasonal rollback target needs a value")],
    )


class SeasonalRollbackTargetStore(Protocol):
    """Keeps seasonal rollback targets by code."""

    def find(self, code: str) -> SeasonalRollbackTarget | None: ...

    def save(self, item: SeasonalRollbackTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalRollbackTarget]: ...


@dataclass
class MemorySeasonalRollbackTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalRollbackTarget]
    order: list[str]

    def find(self, code: str) -> SeasonalRollbackTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalRollbackTarget) -> None:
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

    def list(self) -> list[SeasonalRollbackTarget]:
        out: list[SeasonalRollbackTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_rollback_target_store() -> SeasonalRollbackTargetStore:
    return MemorySeasonalRollbackTargetStore(items={}, order=[])


@dataclass
class CachedSeasonalRollbackTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalRollbackTargetStore
    entries: dict[str, SeasonalRollbackTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalRollbackTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalRollbackTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalRollbackTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalRollbackTarget]:
        return self.inner.list()


def new_cached_seasonal_rollback_target_store(
    inner: MemorySeasonalRollbackTargetStore,
    ttl: int,
    clock: Clock,
) -> SeasonalRollbackTargetStore:
    return CachedSeasonalRollbackTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalRollbackTargetQuery:
    """Selects seasonal rollback targets. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalRollbackTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalRollbackTarget]) -> list[SeasonalRollbackTarget]:
        matched: list[SeasonalRollbackTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_rollback_targets(
    store: SeasonalRollbackTargetStore,
    query: SeasonalRollbackTargetQuery,
) -> list[SeasonalRollbackTarget]:
    return query.apply(store.list())


class SeasonalRollbackTargetModifier(Protocol):
    """One step of the seasonal rollback target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalRollbackTarget, value: float) -> float: ...


@dataclass
class TieredSeasonalRollbackTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalRollbackTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalRollbackTargetCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: SeasonalRollbackTarget, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingSeasonalRollbackTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalRollbackTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelSeasonalRollbackTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalRollbackTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalRollbackTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalRollbackTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSeasonalRollbackTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalRollbackTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalRollbackTargetEngine:
    """Runs the seasonal rollback target steps in order and keeps a trace of each."""

    steps: list[SeasonalRollbackTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalRollbackTarget) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[SeasonalRollbackTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_rollback_target_engine(flags: Registry) -> SeasonalRollbackTargetEngine:
    return SeasonalRollbackTargetEngine(
        steps=[TieredSeasonalRollbackTargetAdjuster(bounds=[6563.0, 7451.0], rates=[1.04, 0.98]), SeasonalRollbackTargetCapacityOffsetAdjuster(weight=1.84), RoundingSeasonalRollbackTargetAdjuster(step=0.1), LabelSeasonalRollbackTargetAdjuster(factors={"west": 1.28}), MinimumSeasonalRollbackTargetAdjuster(minimum=47.0), FlaggedSeasonalRollbackTargetAdjuster(flags=flags, flag="seasonal-rollback-target-primary", percent=5.4)],
        trace=[],
        floor=0.4,
        ceiling=84128.2,
    )


@dataclass
class SeasonalRollbackTargetWorkflow:
    """Moves seasonal rollback targets through their life cycle and keeps a journal of what it did."""

    store: SeasonalRollbackTargetStore
    validator: SeasonalRollbackTargetValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalRollbackTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rollback target {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalRollbackTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rollback target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalRollbackTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rollback target {code} not found")
        result = self.engine.compute(item)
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


def new_seasonal_rollback_target_workflow(
    store: SeasonalRollbackTargetStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalRollbackTargetWorkflow:
    return SeasonalRollbackTargetWorkflow(
        store=store,
        validator=default_seasonal_rollback_target_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_rollback_target_engine(flags),
    )


def normalize_seasonal_rollback_target_code(code: str) -> str:
    """Puts a seasonal rollback target code in its canonical SRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRT-"):
        return clean
    return f"SRT-{clean.replace(' ', '-')}"


def seasonal_rollback_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69873.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69873.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_rollback_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
