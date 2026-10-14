"""Legacy steward schedules: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.steward_allocation.steward_rollup import (
    StewardRollup,
    steward_rollup_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LegacyStewardScheduleStatus(StrEnum):
    """Where a legacy steward schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyStewardSchedule:
    """The record of a legacy steward schedule and its current status."""

    code: str
    title: str
    external_ref: str
    active: bool
    margin: float
    unit: str
    null_ratio: float
    budget: float
    status: LegacyStewardScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStewardScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyStewardScheduleStatus) -> bool:
        match self.status:
            case LegacyStewardScheduleStatus.PLANNED:
                match next_:
                    case LegacyStewardScheduleStatus.SCHEDULED | LegacyStewardScheduleStatus.COMPLETED:
                        return True
                return False
            case LegacyStewardScheduleStatus.SCHEDULED:
                return next_ == LegacyStewardScheduleStatus.IN_PROGRESS
            case LegacyStewardScheduleStatus.IN_PROGRESS:
                match next_:
                    case LegacyStewardScheduleStatus.COMPLETED:
                        return True
                return False
            case LegacyStewardScheduleStatus.COMPLETED:
                return next_ == LegacyStewardScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyStewardScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy steward schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy steward schedule'} {self.code}"

    def effective_value(self) -> float:
        return round(self.budget + self.margin, 2)

    def copy(self) -> LegacyStewardSchedule:
        return LegacyStewardSchedule(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            active=self.active,
            margin=self.margin,
            unit=self.unit,
            null_ratio=self.null_ratio,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_steward_schedule(code: str, title: str) -> LegacyStewardSchedule:
    """Starts a legacy steward schedule in status planned."""
    return LegacyStewardSchedule(
        code=code,
        title=title,
        external_ref="",
        active=False,
        margin=0.0,
        unit="",
        null_ratio=0.0,
        budget=0.0,
        status=LegacyStewardScheduleStatus.PLANNED,
    )


class LegacyStewardScheduleRule(Protocol):
    """A rule a legacy steward schedule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyStewardSchedule) -> list[str]: ...


@dataclass
class LegacyStewardScheduleTitleLengthRule:
    max_length: int

    def check(self, item: LegacyStewardSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStewardScheduleRequiredUnitRule:
    message: str

    def check(self, item: LegacyStewardSchedule) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStewardScheduleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyStewardSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class LegacyStewardScheduleCodePrefixRule:
    prefix: str

    def check(self, item: LegacyStewardSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyStewardScheduleValidator:
    """Runs every rule of a legacy steward schedule."""

    rules: list[LegacyStewardScheduleRule]

    def validate(self, item: LegacyStewardSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyStewardSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyStewardSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_steward_schedule_validator() -> LegacyStewardScheduleValidator:
    return LegacyStewardScheduleValidator(
        rules=[LegacyStewardScheduleTitleLengthRule(max_length=1000), LegacyStewardScheduleRequiredUnitRule(message="legacy steward schedule needs an entry"), LegacyStewardScheduleAllowedTitleRule(allowed=["primary"]), LegacyStewardScheduleCodePrefixRule(prefix="ACM")],
    )


class LegacyStewardScheduleStore(Protocol):
    """Keeps legacy steward schedules by code."""

    def find(self, code: str) -> LegacyStewardSchedule | None: ...

    def save(self, item: LegacyStewardSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyStewardSchedule]: ...


@dataclass
class MemoryLegacyStewardScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyStewardSchedule]
    order: list[str]

    def find(self, code: str) -> LegacyStewardSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyStewardSchedule) -> None:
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

    def list(self) -> list[LegacyStewardSchedule]:
        out: list[LegacyStewardSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_steward_schedule_store() -> LegacyStewardScheduleStore:
    return MemoryLegacyStewardScheduleStore(items={}, order=[])


@dataclass
class CachedLegacyStewardScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyStewardScheduleStore
    entries: dict[str, LegacyStewardSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyStewardSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyStewardSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyStewardSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyStewardSchedule]:
        return self.inner.list()


def new_cached_legacy_steward_schedule_store(
    inner: MemoryLegacyStewardScheduleStore,
    ttl: int,
    clock: Clock,
) -> LegacyStewardScheduleStore:
    return CachedLegacyStewardScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyStewardScheduleQuery:
    """Selects legacy steward schedules. Empty fields match all."""

    unit: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyStewardSchedule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyStewardSchedule]) -> list[LegacyStewardSchedule]:
        matched: list[LegacyStewardSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_steward_schedules(
    store: LegacyStewardScheduleStore,
    query: LegacyStewardScheduleQuery,
) -> list[LegacyStewardSchedule]:
    return query.apply(store.list())


class LegacyStewardScheduleStep(Protocol):
    """One step of the legacy steward schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyStewardSchedule, value: float) -> float: ...


@dataclass
class LegacyStewardScheduleNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: LegacyStewardSchedule, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedLegacyStewardScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyStewardSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyStewardScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyStewardSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyStewardScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyStewardSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyStewardScheduleEngine:
    """Runs the legacy steward schedule steps in order and keeps a trace of each."""

    steps: list[LegacyStewardScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyStewardSchedule) -> float:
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

    def evaluate_all(self, items: list[LegacyStewardSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_steward_schedule_engine(flags: Registry) -> LegacyStewardScheduleEngine:
    return LegacyStewardScheduleEngine(
        steps=[LegacyStewardScheduleNullRatioOffsetAdjuster(weight=1.89), FlaggedLegacyStewardScheduleAdjuster(flags=flags, flag="legacy-steward-schedule-scheduled", percent=-2.5), RoundingLegacyStewardScheduleAdjuster(step=1.0), MinimumLegacyStewardScheduleAdjuster(minimum=28.2)],
        trace=[],
        floor=1.2,
        ceiling=39671.4,
    )


@dataclass
class LegacyStewardScheduleDesk:
    """Moves legacy steward schedules through their life cycle and keeps a journal of what it did."""

    store: LegacyStewardScheduleStore
    validator: LegacyStewardScheduleValidator
    clock: Clock
    journal: list[str]
    engine: LegacyStewardScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy steward schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyStewardScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy steward schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyStewardScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy steward schedule {code} not found")
        result = self.engine.run(item)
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


def new_legacy_steward_schedule_desk(
    store: LegacyStewardScheduleStore,
    clock: Clock,
    flags: Registry,
) -> LegacyStewardScheduleDesk:
    return LegacyStewardScheduleDesk(
        store=store,
        validator=default_legacy_steward_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_steward_schedule_engine(flags),
    )


def normalize_legacy_steward_schedule_code(code: str) -> str:
    """Puts a legacy steward schedule code in its canonical LSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSS-"):
        return clean
    return f"LSS-{clean.replace(' ', '-')}"


def legacy_steward_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_steward_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_steward_rollups_for_schedule(items: list[StewardRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_legacy_steward_schedules_from_rollup(items: list[StewardRollup]) -> list[LegacyStewardSchedule]:
    out: list[LegacyStewardSchedule] = []
    for item in items:
        derived = new_legacy_steward_schedule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_legacy_steward_schedule(item: LegacyStewardSchedule) -> float:
    return steward_rollup_weight(3, True)
