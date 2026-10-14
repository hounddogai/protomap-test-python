"""Replay schedules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ReplayScheduleStatus(StrEnum):
    """Where a replay schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplaySchedule:
    """One replay schedule, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    drift: float
    revision: int
    contact_email: str
    job_id: str
    capacity: int
    active: bool
    null_ratio: float
    column: str
    status: ReplayScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplayScheduleStatus) -> bool:
        match self.status:
            case ReplayScheduleStatus.DRAFT:
                match next_:
                    case ReplayScheduleStatus.PENDING | ReplayScheduleStatus.CLOSED:
                        return True
                return False
            case ReplayScheduleStatus.PENDING:
                return next_ == ReplayScheduleStatus.ACTIVE
            case ReplayScheduleStatus.ACTIVE:
                return next_ == ReplayScheduleStatus.CLOSED
            case ReplayScheduleStatus.SUSPENDED:
                return next_ == ReplayScheduleStatus.CLOSED
        return False

    def move_to(self, next_: ReplayScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'replay schedule'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.drift + self.null_ratio, 2)

    def copy(self) -> ReplaySchedule:
        return ReplaySchedule(
            code=self.code,
            label=self.label,
            cost=self.cost,
            drift=self.drift,
            revision=self.revision,
            contact_email=self.contact_email,
            job_id=self.job_id,
            capacity=self.capacity,
            active=self.active,
            null_ratio=self.null_ratio,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_schedule(code: str, label: str) -> ReplaySchedule:
    """Starts a replay schedule in status draft."""
    return ReplaySchedule(
        code=code,
        label=label,
        cost=0.0,
        drift=0.0,
        revision=0,
        contact_email="",
        job_id="",
        capacity=0,
        active=False,
        null_ratio=0.0,
        column="",
        status=ReplayScheduleStatus.DRAFT,
    )


class ReplayScheduleRule(Protocol):
    """A rule a replay schedule must pass. Check returns its problems, or none."""

    def check(self, item: ReplaySchedule) -> list[str]: ...


@dataclass
class ReplayScheduleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ReplaySchedule) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ReplayScheduleCostRangeRule:
    min: float
    max: float

    def check(self, item: ReplaySchedule) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ReplayScheduleContactEmailLengthRule:
    max_length: int

    def check(self, item: ReplaySchedule) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayScheduleCodePrefixRule:
    prefix: str

    def check(self, item: ReplaySchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayScheduleRequiredLabelRule:
    message: str

    def check(self, item: ReplaySchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayScheduleValidator:
    """Runs every rule of a replay schedule."""

    rules: list[ReplayScheduleRule]

    def validate(self, item: ReplaySchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplaySchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplaySchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_schedule_validator() -> ReplayScheduleValidator:
    return ReplayScheduleValidator(
        rules=[ReplayScheduleRevisionRangeRule(min=255, max=3600), ReplayScheduleCostRangeRule(min=3.1, max=3194.0), ReplayScheduleContactEmailLengthRule(max_length=64), ReplayScheduleCodePrefixRule(prefix="Q"), ReplayScheduleRequiredLabelRule(message="replay schedule needs this field")],
    )


class ReplayScheduleStore(Protocol):
    """Keeps replay schedules by code."""

    def find(self, code: str) -> ReplaySchedule | None: ...

    def save(self, item: ReplaySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplaySchedule]: ...


@dataclass
class MemoryReplayScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplaySchedule]
    order: list[str]

    def find(self, code: str) -> ReplaySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplaySchedule) -> None:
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

    def list(self) -> list[ReplaySchedule]:
        out: list[ReplaySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_schedule_store() -> ReplayScheduleStore:
    return MemoryReplayScheduleStore(items={}, order=[])


@dataclass
class CachedReplayScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayScheduleStore
    entries: dict[str, ReplaySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplaySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplaySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplaySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplaySchedule]:
        return self.inner.list()


def new_cached_replay_schedule_store(
    inner: MemoryReplayScheduleStore,
    ttl: int,
    clock: Clock,
) -> ReplayScheduleStore:
    return CachedReplayScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayScheduleQuery:
    """Selects replay schedules. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplaySchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplaySchedule]) -> list[ReplaySchedule]:
        matched: list[ReplaySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_schedules(store: ReplayScheduleStore, query: ReplayScheduleQuery) -> list[ReplaySchedule]:
    return query.apply(store.list())


class ReplayScheduleModifier(Protocol):
    """One step of the replay schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplaySchedule, value: float) -> float: ...


@dataclass
class LabelReplayScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ReplaySchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplayScheduleDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ReplaySchedule, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class MinimumReplayScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplaySchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentReplayScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplaySchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayScheduleEngine:
    """Runs the replay schedule steps in order and keeps a trace of each."""

    steps: list[ReplayScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplaySchedule) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplaySchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_schedule_engine() -> ReplayScheduleEngine:
    return ReplayScheduleEngine(
        steps=[LabelReplayScheduleAdjuster(factors={"retail": 1.12, "west": 0.97}), ReplayScheduleDriftOffsetAdjuster(weight=1.06), MinimumReplayScheduleAdjuster(minimum=39.2), PercentReplayScheduleAdjuster(percent=21.4)],
        trace=[],
        floor=0.9,
        ceiling=38571.0,
    )


@dataclass
class ReplayScheduleManager:
    """Moves replay schedules through their life cycle and keeps a journal of what it did."""

    store: ReplayScheduleStore
    validator: ReplayScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ReplayScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay schedule {code} not found")
        result = self.engine.price(item)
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


def new_replay_schedule_manager(store: ReplayScheduleStore, clock: Clock) -> ReplayScheduleManager:
    return ReplayScheduleManager(
        store=store,
        validator=default_replay_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_schedule_engine(),
    )


def replay_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_replay_schedule_code(code: str) -> str:
    """Puts a replay schedule code in its canonical RS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RS-"):
        return clean
    return f"RS-{clean.replace(' ', '-')}"


def merge_replay_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
