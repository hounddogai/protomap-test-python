"""Fallback dead letter milestones: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class FallbackDeadLetterMilestoneStatus(StrEnum):
    """Where a fallback dead letter milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackDeadLetterMilestone:
    """One fallback dead letter milestone, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    partition: str
    row_count: int
    status: FallbackDeadLetterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeadLetterMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeadLetterMilestoneStatus) -> bool:
        match self.status:
            case FallbackDeadLetterMilestoneStatus.NEW:
                return next_ == FallbackDeadLetterMilestoneStatus.FAILED
            case FallbackDeadLetterMilestoneStatus.QUEUED:
                match next_:
                    case FallbackDeadLetterMilestoneStatus.FAILED:
                        return True
                return False
            case FallbackDeadLetterMilestoneStatus.RUNNING:
                return next_ == FallbackDeadLetterMilestoneStatus.FAILED
            case FallbackDeadLetterMilestoneStatus.DONE:
                match next_:
                    case FallbackDeadLetterMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDeadLetterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dead letter milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> FallbackDeadLetterMilestone:
        return FallbackDeadLetterMilestone(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            partition=self.partition,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_dead_letter_milestone(code: str, label: str) -> FallbackDeadLetterMilestone:
    """Starts a fallback dead letter milestone in status new."""
    return FallbackDeadLetterMilestone(
        code=code,
        label=label,
        external_ref="",
        partition="",
        row_count=0,
        status=FallbackDeadLetterMilestoneStatus.NEW,
    )


class FallbackDeadLetterMilestoneRule(Protocol):
    """A rule a fallback dead letter milestone must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeadLetterMilestone) -> list[str]: ...


@dataclass
class FallbackDeadLetterMilestoneRequiredLabelRule:
    message: str

    def check(self, item: FallbackDeadLetterMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FallbackDeadLetterMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class FallbackDeadLetterMilestoneRequiredCodeRule:
    message: str

    def check(self, item: FallbackDeadLetterMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterMilestoneExternalRefLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterMilestone) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: FallbackDeadLetterMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackDeadLetterMilestoneValidator:
    """Runs every rule of a fallback dead letter milestone."""

    rules: list[FallbackDeadLetterMilestoneRule]

    def validate(self, item: FallbackDeadLetterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDeadLetterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeadLetterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dead_letter_milestone_validator() -> FallbackDeadLetterMilestoneValidator:
    return FallbackDeadLetterMilestoneValidator(
        rules=[FallbackDeadLetterMilestoneRequiredLabelRule(message="fallback dead letter milestone needs an entry"), FallbackDeadLetterMilestoneLabelLengthRule(max_length=80), FallbackDeadLetterMilestoneAllowedLabelRule(allowed=["tiered"]), FallbackDeadLetterMilestoneRequiredCodeRule(message="fallback dead letter milestone needs a value"), FallbackDeadLetterMilestoneExternalRefLengthRule(max_length=255), FallbackDeadLetterMilestoneCodePrefixRule(prefix="OPS")],
    )


class FallbackDeadLetterMilestoneStore(Protocol):
    """Keeps fallback dead letter milestones by code."""

    def find(self, code: str) -> FallbackDeadLetterMilestone | None: ...

    def save(self, item: FallbackDeadLetterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeadLetterMilestone]: ...


@dataclass
class MemoryFallbackDeadLetterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeadLetterMilestone]
    order: list[str]

    def find(self, code: str) -> FallbackDeadLetterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeadLetterMilestone) -> None:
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

    def list(self) -> list[FallbackDeadLetterMilestone]:
        out: list[FallbackDeadLetterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dead_letter_milestone_store() -> FallbackDeadLetterMilestoneStore:
    return MemoryFallbackDeadLetterMilestoneStore(items={}, order=[])


@dataclass
class CachedFallbackDeadLetterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeadLetterMilestoneStore
    entries: dict[str, FallbackDeadLetterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeadLetterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeadLetterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeadLetterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeadLetterMilestone]:
        return self.inner.list()


def new_cached_fallback_dead_letter_milestone_store(
    inner: MemoryFallbackDeadLetterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeadLetterMilestoneStore:
    return CachedFallbackDeadLetterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeadLetterMilestoneQuery:
    """Selects fallback dead letter milestones. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeadLetterMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeadLetterMilestone]) -> list[FallbackDeadLetterMilestone]:
        matched: list[FallbackDeadLetterMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dead_letter_milestones(
    store: FallbackDeadLetterMilestoneStore,
    query: FallbackDeadLetterMilestoneQuery,
) -> list[FallbackDeadLetterMilestone]:
    return query.apply(store.list())


class FallbackDeadLetterMilestoneAdjuster(Protocol):
    """One step of the fallback dead letter milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeadLetterMilestone, value: float) -> float: ...


@dataclass
class TieredFallbackDeadLetterMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackDeadLetterMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackDeadLetterMilestoneRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: FallbackDeadLetterMilestone, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingFallbackDeadLetterMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackDeadLetterMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackDeadLetterMilestoneEngine:
    """Runs the fallback dead letter milestone steps in order and keeps a trace of each."""

    steps: list[FallbackDeadLetterMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackDeadLetterMilestone) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[FallbackDeadLetterMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_dead_letter_milestone_engine() -> FallbackDeadLetterMilestoneEngine:
    return FallbackDeadLetterMilestoneEngine(
        steps=[TieredFallbackDeadLetterMilestoneAdjuster(bounds=[2745.0, 5916.0, 7793.0], rates=[0.92, 0.99, 0.96]), FallbackDeadLetterMilestoneRowCountOffsetAdjuster(weight=1.46), RoundingFallbackDeadLetterMilestoneAdjuster(step=0.1)],
        trace=[],
        floor=0.7,
        ceiling=68834.3,
    )


@dataclass
class FallbackDeadLetterMilestoneView:
    """How screens and exports show a fallback dead letter milestone."""

    code_text: str
    label: str
    external_ref_text: str
    partition: str
    row_count: str
    status_label: str


def to_fallback_dead_letter_milestone_view(item: FallbackDeadLetterMilestone) -> FallbackDeadLetterMilestoneView:
    return FallbackDeadLetterMilestoneView(
        code_text=item.code,
        label=item.label,
        external_ref_text=item.external_ref,
        partition=item.partition,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_dead_letter_milestone_views(
    items: list[FallbackDeadLetterMilestone],
) -> list[FallbackDeadLetterMilestoneView]:
    views: list[FallbackDeadLetterMilestoneView] = []
    for item in items:
        views.append(to_fallback_dead_letter_milestone_view(item))
    return views


def sum_fallback_dead_letter_milestone_view(view: FallbackDeadLetterMilestoneView) -> float:
    parsed_row_count = int(view.row_count)
    return float(parsed_row_count)


@dataclass
class FallbackDeadLetterMilestoneManager:
    """Moves fallback dead letter milestones through their life cycle and keeps a journal of what it did."""

    store: FallbackDeadLetterMilestoneStore
    validator: FallbackDeadLetterMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDeadLetterMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDeadLetterMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDeadLetterMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter milestone {code} not found")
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


def new_fallback_dead_letter_milestone_manager(
    store: FallbackDeadLetterMilestoneStore,
    clock: Clock,
) -> FallbackDeadLetterMilestoneManager:
    return FallbackDeadLetterMilestoneManager(
        store=store,
        validator=default_fallback_dead_letter_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_dead_letter_milestone_engine(),
    )


def fallback_dead_letter_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_dead_letter_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39885.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39885.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_dead_letter_milestone(score: float) -> str:
    """Names the band a fallback dead letter milestone score falls in."""
    if score < 18.8:
        return "medium"
    if score < 43.8:
        return "low"
    if score < 83.5:
        return "ok"
    return "elevated"


def fallback_dead_letter_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
