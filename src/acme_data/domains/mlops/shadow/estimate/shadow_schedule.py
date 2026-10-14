"""Shadow schedules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ShadowScheduleStatus(StrEnum):
    """Where a shadow schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ShadowSchedule:
    """One shadow schedule, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    rate: float
    attributes: dict[str, str]
    status: ShadowScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ShadowScheduleStatus) -> bool:
        match self.status:
            case ShadowScheduleStatus.PROPOSED:
                return next_ == ShadowScheduleStatus.REJECTED or next_ == ShadowScheduleStatus.WITHDRAWN
            case ShadowScheduleStatus.APPROVED:
                match next_:
                    case ShadowScheduleStatus.REJECTED | ShadowScheduleStatus.WITHDRAWN:
                        return True
                return False
            case ShadowScheduleStatus.REJECTED:
                match next_:
                    case ShadowScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'shadow schedule'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.rate - float(self.capacity), 2)

    def copy(self) -> ShadowSchedule:
        return ShadowSchedule(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            rate=self.rate,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_shadow_schedule(code: str, title: str) -> ShadowSchedule:
    """Starts a shadow schedule in status proposed."""
    return ShadowSchedule(
        code=code,
        title=title,
        capacity=0,
        rate=0.0,
        attributes={},
        status=ShadowScheduleStatus.PROPOSED,
    )


class ShadowScheduleRule(Protocol):
    """A rule a shadow schedule must pass. Check returns its problems, or none."""

    def check(self, item: ShadowSchedule) -> list[str]: ...


@dataclass
class ShadowScheduleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ShadowSchedule) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowScheduleRequiredTitleRule:
    message: str

    def check(self, item: ShadowSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowScheduleCodePrefixRule:
    prefix: str

    def check(self, item: ShadowSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowScheduleValidator:
    """Runs every rule of a shadow schedule."""

    rules: list[ShadowScheduleRule]

    def validate(self, item: ShadowSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_schedule_validator() -> ShadowScheduleValidator:
    return ShadowScheduleValidator(
        rules=[ShadowScheduleCapacityRangeRule(min=64, max=1000), ShadowScheduleRequiredTitleRule(message="shadow schedule needs this field"), ShadowScheduleCodePrefixRule(prefix="X")],
    )


class ShadowScheduleStore(Protocol):
    """Keeps shadow schedules by code."""

    def find(self, code: str) -> ShadowSchedule | None: ...

    def save(self, item: ShadowSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowSchedule]: ...


@dataclass
class MemoryShadowScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowSchedule]
    order: list[str]

    def find(self, code: str) -> ShadowSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowSchedule) -> None:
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

    def list(self) -> list[ShadowSchedule]:
        out: list[ShadowSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_schedule_store() -> ShadowScheduleStore:
    return MemoryShadowScheduleStore(items={}, order=[])


@dataclass
class CachedShadowScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowScheduleStore
    entries: dict[str, ShadowSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowSchedule]:
        return self.inner.list()


def new_cached_shadow_schedule_store(
    inner: MemoryShadowScheduleStore,
    ttl: int,
    clock: Clock,
) -> ShadowScheduleStore:
    return CachedShadowScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowScheduleQuery:
    """Selects shadow schedules. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowSchedule]) -> list[ShadowSchedule]:
        matched: list[ShadowSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_schedules(store: ShadowScheduleStore, query: ShadowScheduleQuery) -> list[ShadowSchedule]:
    return query.apply(store.list())


class ShadowScheduleFactor(Protocol):
    """One step of the shadow schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowSchedule, value: float) -> float: ...


@dataclass
class TitleShadowScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ShadowSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentShadowScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumShadowScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedShadowScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingShadowScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ShadowScheduleCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ShadowSchedule, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class ShadowScheduleEngine:
    """Runs the shadow schedule steps in order and keeps a trace of each."""

    steps: list[ShadowScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ShadowSchedule) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_shadow_schedule_engine(flags: Registry) -> ShadowScheduleEngine:
    return ShadowScheduleEngine(
        steps=[TitleShadowScheduleAdjuster(factors={"retail": 0.93}), PercentShadowScheduleAdjuster(percent=19.2), MinimumShadowScheduleAdjuster(minimum=48.3), FlaggedShadowScheduleAdjuster(flags=flags, flag="shadow-schedule-scheduled", percent=-6.9), RoundingShadowScheduleAdjuster(step=0.25), ShadowScheduleCapacityOffsetAdjuster(weight=0.15)],
        trace=[],
        floor=2.2,
        ceiling=77309.7,
    )


@dataclass
class ShadowScheduleCoordinator:
    """Moves shadow schedules through their life cycle and keeps a journal of what it did."""

    store: ShadowScheduleStore
    validator: ShadowScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ShadowScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow schedule {code} not found")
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


def new_shadow_schedule_coordinator(
    store: ShadowScheduleStore,
    clock: Clock,
    flags: Registry,
) -> ShadowScheduleCoordinator:
    return ShadowScheduleCoordinator(
        store=store,
        validator=default_shadow_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_schedule_engine(flags),
    )


def merge_shadow_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def shadow_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2616.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2616.0:
            break
        spent += amount
        accepted += 1
    return accepted
