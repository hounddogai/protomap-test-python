"""Scheduled schedule snapshots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledScheduleSnapshotStatus(StrEnum):
    """Where a scheduled schedule snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledScheduleSnapshot:
    """One scheduled schedule snapshot, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    grace_days: int
    limit: int
    active: bool
    capacity: int
    amount: float
    status: ScheduledScheduleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledScheduleSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledScheduleSnapshotStatus) -> bool:
        match self.status:
            case ScheduledScheduleSnapshotStatus.DRAFT:
                return next_ == ScheduledScheduleSnapshotStatus.PENDING or next_ == ScheduledScheduleSnapshotStatus.SUSPENDED
            case ScheduledScheduleSnapshotStatus.PENDING:
                return next_ == ScheduledScheduleSnapshotStatus.ACTIVE or next_ == ScheduledScheduleSnapshotStatus.CLOSED
            case ScheduledScheduleSnapshotStatus.ACTIVE:
                match next_:
                    case ScheduledScheduleSnapshotStatus.SUSPENDED | ScheduledScheduleSnapshotStatus.CLOSED:
                        return True
                return False
            case ScheduledScheduleSnapshotStatus.SUSPENDED:
                match next_:
                    case ScheduledScheduleSnapshotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledScheduleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.grace_days) * self.amount, 2)

    def copy(self) -> ScheduledScheduleSnapshot:
        return ScheduledScheduleSnapshot(
            code=self.code,
            title=self.title,
            budget=self.budget,
            grace_days=self.grace_days,
            limit=self.limit,
            active=self.active,
            capacity=self.capacity,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_schedule_snapshot(code: str, title: str) -> ScheduledScheduleSnapshot:
    """Starts a scheduled schedule snapshot in status draft."""
    return ScheduledScheduleSnapshot(
        code=code,
        title=title,
        budget=0.0,
        grace_days=0,
        limit=0,
        active=False,
        capacity=0,
        amount=0.0,
        status=ScheduledScheduleSnapshotStatus.DRAFT,
    )


class ScheduledScheduleSnapshotRule(Protocol):
    """A rule a scheduled schedule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledScheduleSnapshot) -> list[str]: ...


@dataclass
class ScheduledScheduleSnapshotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledScheduleSnapshot) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledScheduleSnapshotRequiredTitleRule:
    message: str

    def check(self, item: ScheduledScheduleSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledScheduleSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleSnapshotValidator:
    """Runs every rule of a scheduled schedule snapshot."""

    rules: list[ScheduledScheduleSnapshotRule]

    def validate(self, item: ScheduledScheduleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledScheduleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledScheduleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_snapshot_validator() -> ScheduledScheduleSnapshotValidator:
    return ScheduledScheduleSnapshotValidator(
        rules=[ScheduledScheduleSnapshotGraceDaysRangeRule(min=120, max=120), ScheduledScheduleSnapshotRequiredTitleRule(message="scheduled schedule snapshot needs an entry"), ScheduledScheduleSnapshotTitleLengthRule(max_length=64)],
    )


class ScheduledScheduleSnapshotStore(Protocol):
    """Keeps scheduled schedule snapshots by code."""

    def find(self, code: str) -> ScheduledScheduleSnapshot | None: ...

    def save(self, item: ScheduledScheduleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledScheduleSnapshot]: ...


@dataclass
class MemoryScheduledScheduleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledScheduleSnapshot]
    order: list[str]

    def find(self, code: str) -> ScheduledScheduleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledScheduleSnapshot) -> None:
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

    def list(self) -> list[ScheduledScheduleSnapshot]:
        out: list[ScheduledScheduleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schedule_snapshot_store() -> ScheduledScheduleSnapshotStore:
    return MemoryScheduledScheduleSnapshotStore(items={}, order=[])


@dataclass
class CachedScheduledScheduleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledScheduleSnapshotStore
    entries: dict[str, ScheduledScheduleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledScheduleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledScheduleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledScheduleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledScheduleSnapshot]:
        return self.inner.list()


def new_cached_scheduled_schedule_snapshot_store(
    inner: MemoryScheduledScheduleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledScheduleSnapshotStore:
    return CachedScheduledScheduleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledScheduleSnapshotQuery:
    """Selects scheduled schedule snapshots. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledScheduleSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledScheduleSnapshot]) -> list[ScheduledScheduleSnapshot]:
        matched: list[ScheduledScheduleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schedule_snapshots(
    store: ScheduledScheduleSnapshotStore,
    query: ScheduledScheduleSnapshotQuery,
) -> list[ScheduledScheduleSnapshot]:
    return query.apply(store.list())


class ScheduledScheduleSnapshotStep(Protocol):
    """One step of the scheduled schedule snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledScheduleSnapshot, value: float) -> float: ...


@dataclass
class MinimumScheduledScheduleSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledScheduleSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledScheduleSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledScheduleSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledScheduleSnapshotGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ScheduledScheduleSnapshot, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class ScheduledScheduleSnapshotEngine:
    """Runs the scheduled schedule snapshot steps in order and keeps a trace of each."""

    steps: list[ScheduledScheduleSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledScheduleSnapshot) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ScheduledScheduleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_schedule_snapshot_engine() -> ScheduledScheduleSnapshotEngine:
    return ScheduledScheduleSnapshotEngine(
        steps=[MinimumScheduledScheduleSnapshotAdjuster(minimum=11.1), RoundingScheduledScheduleSnapshotAdjuster(step=5.0), ScheduledScheduleSnapshotGraceDaysOffsetAdjuster(weight=1.45)],
        trace=[],
        floor=1.2,
        ceiling=60357.8,
    )


@dataclass
class ScheduledScheduleSnapshotView:
    """How screens and exports show a scheduled schedule snapshot."""

    code_text: str
    title_text: str
    budget_text: str
    grace_days: str
    limit: str
    active_text: str
    capacity_text: str
    amount: str
    status_label: str


def to_scheduled_schedule_snapshot_view(item: ScheduledScheduleSnapshot) -> ScheduledScheduleSnapshotView:
    return ScheduledScheduleSnapshotView(
        code_text=item.code,
        title_text=item.title,
        budget_text=format(item.budget, ".2f"),
        grace_days=str(item.grace_days),
        limit=str(item.limit),
        active_text=f"{item.active}",
        capacity_text=str(item.capacity),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schedule_snapshot_views(
    items: list[ScheduledScheduleSnapshot],
) -> list[ScheduledScheduleSnapshotView]:
    views: list[ScheduledScheduleSnapshotView] = []
    for item in items:
        views.append(to_scheduled_schedule_snapshot_view(item))
    return views


def sum_scheduled_schedule_snapshot_view(view: ScheduledScheduleSnapshotView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_grace_days = int(view.grace_days)
    parsed_limit = int(view.limit)
    return parsed_budget + float(parsed_grace_days) + float(parsed_limit)


def merge_scheduled_schedule_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_schedule_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_scheduled_schedule_snapshot_code(code: str) -> str:
    """Puts a scheduled schedule snapshot code in its canonical SSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSS-"):
        return clean
    return f"SSS-{clean.replace(' ', '-')}"
