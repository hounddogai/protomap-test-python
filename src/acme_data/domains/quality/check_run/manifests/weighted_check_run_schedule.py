"""Weighted check run schedules: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class WeightedCheckRunScheduleStatus(StrEnum):
    """Where a weighted check run schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedCheckRunSchedule:
    """A weighted check run schedule as the check run team keeps it."""

    code: str
    title: str
    description: str
    quantity: int
    capacity: int
    owner_team: str
    column: str
    threshold: float
    attempts: int
    status: WeightedCheckRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCheckRunScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedCheckRunScheduleStatus) -> bool:
        match self.status:
            case WeightedCheckRunScheduleStatus.NEW:
                return next_ == WeightedCheckRunScheduleStatus.QUEUED or next_ == WeightedCheckRunScheduleStatus.DONE
            case WeightedCheckRunScheduleStatus.QUEUED:
                return next_ == WeightedCheckRunScheduleStatus.RUNNING or next_ == WeightedCheckRunScheduleStatus.FAILED
            case WeightedCheckRunScheduleStatus.RUNNING:
                match next_:
                    case WeightedCheckRunScheduleStatus.DONE:
                        return True
                return False
            case WeightedCheckRunScheduleStatus.DONE:
                return next_ == WeightedCheckRunScheduleStatus.FAILED
        return False

    def move_to(self, next_: WeightedCheckRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted check run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.quantity) + self.threshold, 2)

    def copy(self) -> WeightedCheckRunSchedule:
        return WeightedCheckRunSchedule(
            code=self.code,
            title=self.title,
            description=self.description,
            quantity=self.quantity,
            capacity=self.capacity,
            owner_team=self.owner_team,
            column=self.column,
            threshold=self.threshold,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_check_run_schedule(code: str, title: str) -> WeightedCheckRunSchedule:
    """Starts a weighted check run schedule in status new."""
    return WeightedCheckRunSchedule(
        code=code,
        title=title,
        description="",
        quantity=0,
        capacity=0,
        owner_team="",
        column="",
        threshold=0.0,
        attempts=0,
        status=WeightedCheckRunScheduleStatus.NEW,
    )


class WeightedCheckRunScheduleRule(Protocol):
    """A rule a weighted check run schedule must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCheckRunSchedule) -> list[str]: ...


@dataclass
class WeightedCheckRunScheduleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCheckRunSchedule) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCheckRunScheduleRequiredOwnerTeamRule:
    message: str

    def check(self, item: WeightedCheckRunSchedule) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCheckRunScheduleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCheckRunSchedule) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class WeightedCheckRunScheduleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedCheckRunSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class WeightedCheckRunScheduleRequiredTitleRule:
    message: str

    def check(self, item: WeightedCheckRunSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCheckRunScheduleRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedCheckRunSchedule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCheckRunScheduleValidator:
    """Runs every rule of a weighted check run schedule."""

    rules: list[WeightedCheckRunScheduleRule]

    def validate(self, item: WeightedCheckRunSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCheckRunSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCheckRunSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_check_run_schedule_validator() -> WeightedCheckRunScheduleValidator:
    return WeightedCheckRunScheduleValidator(
        rules=[WeightedCheckRunScheduleQuantityRangeRule(min=16, max=80), WeightedCheckRunScheduleRequiredOwnerTeamRule(message="weighted check run schedule needs this field"), WeightedCheckRunScheduleCapacityRangeRule(min=120, max=120), WeightedCheckRunScheduleAllowedTitleRule(allowed=[]), WeightedCheckRunScheduleRequiredTitleRule(message="weighted check run schedule needs a value"), WeightedCheckRunScheduleRequiredDescriptionRule(message="weighted check run schedule needs a value")],
    )


class WeightedCheckRunScheduleStore(Protocol):
    """Keeps weighted check run schedules by code."""

    def find(self, code: str) -> WeightedCheckRunSchedule | None: ...

    def save(self, item: WeightedCheckRunSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCheckRunSchedule]: ...


@dataclass
class MemoryWeightedCheckRunScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCheckRunSchedule]
    order: list[str]

    def find(self, code: str) -> WeightedCheckRunSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCheckRunSchedule) -> None:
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

    def list(self) -> list[WeightedCheckRunSchedule]:
        out: list[WeightedCheckRunSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_check_run_schedule_store() -> WeightedCheckRunScheduleStore:
    return MemoryWeightedCheckRunScheduleStore(items={}, order=[])


@dataclass
class CachedWeightedCheckRunScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCheckRunScheduleStore
    entries: dict[str, WeightedCheckRunSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCheckRunSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCheckRunSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCheckRunSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCheckRunSchedule]:
        return self.inner.list()


def new_cached_weighted_check_run_schedule_store(
    inner: MemoryWeightedCheckRunScheduleStore,
    ttl: int,
    clock: Clock,
) -> WeightedCheckRunScheduleStore:
    return CachedWeightedCheckRunScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCheckRunScheduleQuery:
    """Selects weighted check run schedules. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCheckRunSchedule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCheckRunSchedule]) -> list[WeightedCheckRunSchedule]:
        matched: list[WeightedCheckRunSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_check_run_schedules(
    store: WeightedCheckRunScheduleStore,
    query: WeightedCheckRunScheduleQuery,
) -> list[WeightedCheckRunSchedule]:
    return query.apply(store.list())


class WeightedCheckRunScheduleModifier(Protocol):
    """One step of the weighted check run schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCheckRunSchedule, value: float) -> float: ...


@dataclass
class FlaggedWeightedCheckRunScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedCheckRunSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedCheckRunScheduleAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: WeightedCheckRunSchedule, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredWeightedCheckRunScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCheckRunSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamWeightedCheckRunScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: WeightedCheckRunSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedCheckRunScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCheckRunSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedCheckRunScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedCheckRunSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedCheckRunScheduleEngine:
    """Runs the weighted check run schedule steps in order and keeps a trace of each."""

    steps: list[WeightedCheckRunScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedCheckRunSchedule) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedCheckRunSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_check_run_schedule_engine(flags: Registry) -> WeightedCheckRunScheduleEngine:
    return WeightedCheckRunScheduleEngine(
        steps=[FlaggedWeightedCheckRunScheduleAdjuster(flags=flags, flag="weighted-check-run-schedule-pending", percent=-9.2), WeightedCheckRunScheduleAttemptsOffsetAdjuster(weight=0.21), TieredWeightedCheckRunScheduleAdjuster(bounds=[311.0, 733.0, 2542.0, 6068.0], rates=[1.09, 1.06, 1.12, 1.18]), OwnerTeamWeightedCheckRunScheduleAdjuster(factors={"north": 1.1, "west": 0.82}), RoundingWeightedCheckRunScheduleAdjuster(step=1.0), PercentWeightedCheckRunScheduleAdjuster(percent=11.8)],
        trace=[],
        floor=5.0,
        ceiling=26366.7,
    )


@dataclass
class WeightedCheckRunScheduleView:
    """How screens and exports show a weighted check run schedule."""

    code: str
    title: str
    description: str
    quantity: str
    capacity: str
    owner_team: str
    column: str
    threshold: str
    attempts: str
    status_label: str


def to_weighted_check_run_schedule_view(item: WeightedCheckRunSchedule) -> WeightedCheckRunScheduleView:
    return WeightedCheckRunScheduleView(
        code=item.code,
        title=item.title,
        description=item.description,
        quantity=str(item.quantity),
        capacity=str(item.capacity),
        owner_team=item.owner_team,
        column=item.column,
        threshold=format(item.threshold, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_check_run_schedule_views(
    items: list[WeightedCheckRunSchedule],
) -> list[WeightedCheckRunScheduleView]:
    views: list[WeightedCheckRunScheduleView] = []
    for item in items:
        views.append(to_weighted_check_run_schedule_view(item))
    return views


def sum_weighted_check_run_schedule_view(view: WeightedCheckRunScheduleView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_capacity = int(view.capacity)
    parsed_threshold = float(view.threshold)
    return float(parsed_quantity) + float(parsed_capacity) + parsed_threshold


@dataclass
class WeightedCheckRunScheduleCoordinator:
    """Moves weighted check run schedules through their life cycle and keeps a journal of what it did."""

    store: WeightedCheckRunScheduleStore
    validator: WeightedCheckRunScheduleValidator
    clock: Clock
    journal: list[str]
    engine: WeightedCheckRunScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted check run schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCheckRunScheduleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted check run schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCheckRunScheduleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted check run schedule {code} not found")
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


def new_weighted_check_run_schedule_coordinator(
    store: WeightedCheckRunScheduleStore,
    clock: Clock,
    flags: Registry,
) -> WeightedCheckRunScheduleCoordinator:
    return WeightedCheckRunScheduleCoordinator(
        store=store,
        validator=default_weighted_check_run_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_check_run_schedule_engine(flags),
    )


def weighted_check_run_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def weighted_check_run_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_check_run_schedule_code(code: str) -> str:
    """Puts a weighted check run schedule code in its canonical WCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCRS-"):
        return clean
    return f"WCRS-{clean.replace(' ', '-')}"


def weighted_check_run_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
