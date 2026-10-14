"""Schedule groups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleGroupStatus(StrEnum):
    """Where a schedule group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduleGroup:
    """A schedule group as the schedule team keeps it."""

    code: str
    title: str
    tags: list[str]
    column: str
    minimum: float
    duration_minutes: int
    ratio: float
    status: ScheduleGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduleGroupStatus) -> bool:
        match self.status:
            case ScheduleGroupStatus.NEW:
                match next_:
                    case ScheduleGroupStatus.QUEUED | ScheduleGroupStatus.FAILED:
                        return True
                return False
            case ScheduleGroupStatus.QUEUED:
                return next_ == ScheduleGroupStatus.FAILED
            case ScheduleGroupStatus.RUNNING:
                return next_ == ScheduleGroupStatus.DONE or next_ == ScheduleGroupStatus.FAILED
            case ScheduleGroupStatus.DONE:
                match next_:
                    case ScheduleGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.minimum - self.ratio, 2)

    def copy(self) -> ScheduleGroup:
        return ScheduleGroup(
            code=self.code,
            title=self.title,
            tags=self.tags,
            column=self.column,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schedule_group(code: str, title: str) -> ScheduleGroup:
    """Starts a schedule group in status new."""
    return ScheduleGroup(
        code=code,
        title=title,
        tags=[],
        column="",
        minimum=0.0,
        duration_minutes=0,
        ratio=0.0,
        status=ScheduleGroupStatus.NEW,
    )


class ScheduleGroupRule(Protocol):
    """A rule a schedule group must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleGroup) -> list[str]: ...


@dataclass
class ScheduleGroupColumnLengthRule:
    max_length: int

    def check(self, item: ScheduleGroup) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleGroupMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleGroup) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleGroupCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleGroupRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleGroup) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduleGroupRequiredTitleRule:
    message: str

    def check(self, item: ScheduleGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleGroupValidator:
    """Runs every rule of a schedule group."""

    rules: list[ScheduleGroupRule]

    def validate(self, item: ScheduleGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_group_validator() -> ScheduleGroupValidator:
    return ScheduleGroupValidator(
        rules=[ScheduleGroupColumnLengthRule(max_length=16), ScheduleGroupMinimumRangeRule(min=9.1, max=4340.9), ScheduleGroupCodeLengthRule(max_length=80), ScheduleGroupRatioRangeRule(min=7.5, max=4594.6), ScheduleGroupRequiredTitleRule(message="schedule group needs a value")],
    )


class ScheduleGroupStore(Protocol):
    """Keeps schedule groups by code."""

    def find(self, code: str) -> ScheduleGroup | None: ...

    def save(self, item: ScheduleGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleGroup]: ...


@dataclass
class MemoryScheduleGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleGroup]
    order: list[str]

    def find(self, code: str) -> ScheduleGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleGroup) -> None:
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

    def list(self) -> list[ScheduleGroup]:
        out: list[ScheduleGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_group_store() -> ScheduleGroupStore:
    return MemoryScheduleGroupStore(items={}, order=[])


@dataclass
class CachedScheduleGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleGroupStore
    entries: dict[str, ScheduleGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleGroup]:
        return self.inner.list()


def new_cached_schedule_group_store(inner: MemoryScheduleGroupStore, ttl: int, clock: Clock) -> ScheduleGroupStore:
    return CachedScheduleGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleGroupQuery:
    """Selects schedule groups. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleGroup]) -> list[ScheduleGroup]:
        matched: list[ScheduleGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_groups(store: ScheduleGroupStore, query: ScheduleGroupQuery) -> list[ScheduleGroup]:
    return query.apply(store.list())


class ScheduleGroupStep(Protocol):
    """One step of the schedule group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleGroup, value: float) -> float: ...


@dataclass
class MinimumScheduleGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduleGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduleGroupDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ScheduleGroup, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class RoundingScheduleGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduleGroupEngine:
    """Runs the schedule group steps in order and keeps a trace of each."""

    steps: list[ScheduleGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduleGroup) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schedule_group_engine(flags: Registry) -> ScheduleGroupEngine:
    return ScheduleGroupEngine(
        steps=[MinimumScheduleGroupAdjuster(minimum=28.0), FlaggedScheduleGroupAdjuster(flags=flags, flag="schedule-group-global", percent=3.7), ScheduleGroupDurationMinutesOffsetAdjuster(weight=1.17), RoundingScheduleGroupAdjuster(step=0.5)],
        trace=[],
        floor=3.6,
        ceiling=65307.4,
    )


@dataclass
class ScheduleGroupDesk:
    """Moves schedule groups through their life cycle and keeps a journal of what it did."""

    store: ScheduleGroupStore
    validator: ScheduleGroupValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_schedule_group_desk(store: ScheduleGroupStore, clock: Clock, flags: Registry) -> ScheduleGroupDesk:
    return ScheduleGroupDesk(
        store=store,
        validator=default_schedule_group_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_group_engine(flags),
    )


def normalize_schedule_group_code(code: str) -> str:
    """Puts a schedule group code in its canonical SG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SG-"):
        return clean
    return f"SG-{clean.replace(' ', '-')}"


def probe_schedule_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def schedule_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_schedule_group(score: float) -> str:
    """Names the band a schedule group score falls in."""
    if score < 14.7:
        return "medium"
    if score < 42.1:
        return "elevated"
    if score < 73.8:
        return "minimal"
    if score < 76.5:
        return "low"
    return "high"
