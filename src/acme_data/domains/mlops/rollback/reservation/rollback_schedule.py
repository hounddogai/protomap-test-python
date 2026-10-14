"""Rollback schedules: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollbackScheduleStatus(StrEnum):
    """Where a rollback schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollbackSchedule:
    """A rollback schedule as the rollback team keeps it."""

    code: str
    label: str
    watermark: int
    active: bool
    category: str
    owner_id: str
    revision: int
    window_days: int
    pinned: bool
    segment: str
    status: RollbackScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollbackScheduleStatus) -> bool:
        match self.status:
            case RollbackScheduleStatus.OPEN:
                return next_ == RollbackScheduleStatus.IN_REVIEW or next_ == RollbackScheduleStatus.RESOLVED
            case RollbackScheduleStatus.IN_REVIEW:
                match next_:
                    case RollbackScheduleStatus.ARCHIVED:
                        return True
                return False
            case RollbackScheduleStatus.RESOLVED:
                return next_ == RollbackScheduleStatus.REOPENED or next_ == RollbackScheduleStatus.ARCHIVED
            case RollbackScheduleStatus.REOPENED:
                return next_ == RollbackScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: RollbackScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.watermark) * float(self.revision), 2)

    def copy(self) -> RollbackSchedule:
        return RollbackSchedule(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            active=self.active,
            category=self.category,
            owner_id=self.owner_id,
            revision=self.revision,
            window_days=self.window_days,
            pinned=self.pinned,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rollback_schedule(code: str, label: str) -> RollbackSchedule:
    """Starts a rollback schedule in status open."""
    return RollbackSchedule(
        code=code,
        label=label,
        watermark=0,
        active=False,
        category="",
        owner_id="",
        revision=0,
        window_days=0,
        pinned=False,
        segment="",
        status=RollbackScheduleStatus.OPEN,
    )


class RollbackScheduleRule(Protocol):
    """A rule a rollback schedule must pass. Check returns its problems, or none."""

    def check(self, item: RollbackSchedule) -> list[str]: ...


@dataclass
class RollbackScheduleRequiredLabelRule:
    message: str

    def check(self, item: RollbackSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackScheduleCategoryLengthRule:
    max_length: int

    def check(self, item: RollbackSchedule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackScheduleCodeLengthRule:
    max_length: int

    def check(self, item: RollbackSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackScheduleValidator:
    """Runs every rule of a rollback schedule."""

    rules: list[RollbackScheduleRule]

    def validate(self, item: RollbackSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_schedule_validator() -> RollbackScheduleValidator:
    return RollbackScheduleValidator(
        rules=[RollbackScheduleRequiredLabelRule(message="rollback schedule needs this field"), RollbackScheduleCategoryLengthRule(max_length=64), RollbackScheduleCodeLengthRule(max_length=1000)],
    )


class RollbackScheduleStore(Protocol):
    """Keeps rollback schedules by code."""

    def find(self, code: str) -> RollbackSchedule | None: ...

    def save(self, item: RollbackSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackSchedule]: ...


@dataclass
class MemoryRollbackScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackSchedule]
    order: list[str]

    def find(self, code: str) -> RollbackSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackSchedule) -> None:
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

    def list(self) -> list[RollbackSchedule]:
        out: list[RollbackSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_schedule_store() -> RollbackScheduleStore:
    return MemoryRollbackScheduleStore(items={}, order=[])


@dataclass
class CachedRollbackScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackScheduleStore
    entries: dict[str, RollbackSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackSchedule]:
        return self.inner.list()


def new_cached_rollback_schedule_store(
    inner: MemoryRollbackScheduleStore,
    ttl: int,
    clock: Clock,
) -> RollbackScheduleStore:
    return CachedRollbackScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackScheduleQuery:
    """Selects rollback schedules. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackSchedule]) -> list[RollbackSchedule]:
        matched: list[RollbackSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_schedules(store: RollbackScheduleStore, query: RollbackScheduleQuery) -> list[RollbackSchedule]:
    return query.apply(store.list())


class RollbackScheduleAdjuster(Protocol):
    """One step of the rollback schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackSchedule, value: float) -> float: ...


@dataclass
class FlaggedRollbackScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollbackScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollbackScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackScheduleEngine:
    """Runs the rollback schedule steps in order and keeps a trace of each."""

    steps: list[RollbackScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackSchedule) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[RollbackSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_schedule_engine(flags: Registry) -> RollbackScheduleEngine:
    return RollbackScheduleEngine(
        steps=[FlaggedRollbackScheduleAdjuster(flags=flags, flag="rollback-schedule-rolling", percent=9.0), RoundingRollbackScheduleAdjuster(step=0.05), PercentRollbackScheduleAdjuster(percent=17.9)],
        trace=[],
        floor=1.6,
        ceiling=9595.7,
    )


@dataclass
class RollbackScheduleView:
    """How screens and exports show a rollback schedule."""

    code: str
    label_text: str
    watermark: str
    active: str
    category: str
    owner_id: str
    revision: str
    window_days: str
    pinned_text: str
    segment: str
    status_label: str


def to_rollback_schedule_view(item: RollbackSchedule) -> RollbackScheduleView:
    return RollbackScheduleView(
        code=item.code,
        label_text=item.label,
        watermark=str(item.watermark),
        active=f"{item.active}",
        category=truncate(item.category, 120),
        owner_id=truncate(item.owner_id, 40),
        revision=str(item.revision),
        window_days=str(item.window_days),
        pinned_text=f"{item.pinned}",
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_schedule_views(items: list[RollbackSchedule]) -> list[RollbackScheduleView]:
    views: list[RollbackScheduleView] = []
    for item in items:
        views.append(to_rollback_schedule_view(item))
    return views


def sum_rollback_schedule_view(view: RollbackScheduleView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_revision = int(view.revision)
    parsed_window_days = int(view.window_days)
    return float(parsed_watermark) + float(parsed_revision) + float(parsed_window_days)


def probe_rollback_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rollback_schedule(score: float) -> str:
    """Names the band a rollback schedule score falls in."""
    if score < 12.1:
        return "watch"
    if score < 75.0:
        return "minimal"
    if score < 79.0:
        return "ok"
    if score < 90.0:
        return "elevated"
    return "low"


def normalize_rollback_schedule_code(code: str) -> str:
    """Puts a rollback schedule code in its canonical RS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RS-"):
        return clean
    return f"RS-{clean.replace(' ', '-')}"
