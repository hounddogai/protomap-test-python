"""Measure schedules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MeasureScheduleStatus(StrEnum):
    """Where a measure schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MeasureSchedule:
    """A measure schedule as the measure team keeps it."""

    code: str
    label: str
    category: str
    tags: list[str]
    archived: bool
    window_days: int
    threshold: float
    priority: int
    description: str
    dataset_id: str
    status: MeasureScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureScheduleStatus) -> bool:
        match self.status:
            case MeasureScheduleStatus.REQUESTED:
                match next_:
                    case MeasureScheduleStatus.REVOKED | MeasureScheduleStatus.EXPIRED:
                        return True
                return False
            case MeasureScheduleStatus.GRANTED:
                return next_ == MeasureScheduleStatus.REVOKED
            case MeasureScheduleStatus.REVOKED:
                return next_ == MeasureScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: MeasureScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'measure schedule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.priority) - float(self.window_days), 2)

    def copy(self) -> MeasureSchedule:
        return MeasureSchedule(
            code=self.code,
            label=self.label,
            category=self.category,
            tags=self.tags,
            archived=self.archived,
            window_days=self.window_days,
            threshold=self.threshold,
            priority=self.priority,
            description=self.description,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_measure_schedule(code: str, label: str) -> MeasureSchedule:
    """Starts a measure schedule in status requested."""
    return MeasureSchedule(
        code=code,
        label=label,
        category="",
        tags=[],
        archived=False,
        window_days=0,
        threshold=0.0,
        priority=0,
        description="",
        dataset_id="",
        status=MeasureScheduleStatus.REQUESTED,
    )


class MeasureScheduleRule(Protocol):
    """A rule a measure schedule must pass. Check returns its problems, or none."""

    def check(self, item: MeasureSchedule) -> list[str]: ...


@dataclass
class MeasureScheduleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: MeasureSchedule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class MeasureScheduleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: MeasureSchedule) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class MeasureScheduleRequiredCategoryRule:
    message: str

    def check(self, item: MeasureSchedule) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureScheduleCategoryLengthRule:
    max_length: int

    def check(self, item: MeasureSchedule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureScheduleDescriptionLengthRule:
    max_length: int

    def check(self, item: MeasureSchedule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureScheduleValidator:
    """Runs every rule of a measure schedule."""

    rules: list[MeasureScheduleRule]

    def validate(self, item: MeasureSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_schedule_validator() -> MeasureScheduleValidator:
    return MeasureScheduleValidator(
        rules=[MeasureScheduleTagsLimitRule(max_count=120, banned=[]), MeasureScheduleWindowDaysRangeRule(min=120, max=1000), MeasureScheduleRequiredCategoryRule(message="measure schedule needs a value"), MeasureScheduleCategoryLengthRule(max_length=255), MeasureScheduleDescriptionLengthRule(max_length=120)],
    )


class MeasureScheduleStore(Protocol):
    """Keeps measure schedules by code."""

    def find(self, code: str) -> MeasureSchedule | None: ...

    def save(self, item: MeasureSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureSchedule]: ...


@dataclass
class MemoryMeasureScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureSchedule]
    order: list[str]

    def find(self, code: str) -> MeasureSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureSchedule) -> None:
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

    def list(self) -> list[MeasureSchedule]:
        out: list[MeasureSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_schedule_store() -> MeasureScheduleStore:
    return MemoryMeasureScheduleStore(items={}, order=[])


@dataclass
class CachedMeasureScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureScheduleStore
    entries: dict[str, MeasureSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureSchedule]:
        return self.inner.list()


def new_cached_measure_schedule_store(
    inner: MemoryMeasureScheduleStore,
    ttl: int,
    clock: Clock,
) -> MeasureScheduleStore:
    return CachedMeasureScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureScheduleQuery:
    """Selects measure schedules. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureSchedule]) -> list[MeasureSchedule]:
        matched: list[MeasureSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_schedules(store: MeasureScheduleStore, query: MeasureScheduleQuery) -> list[MeasureSchedule]:
    return query.apply(store.list())


@dataclass
class MeasureScheduleView:
    """How screens and exports show a measure schedule."""

    code_text: str
    label: str
    category: str
    archived: str
    window_days: str
    threshold_text: str
    priority_text: str
    description: str
    dataset_id: str
    status_label: str


def to_measure_schedule_view(item: MeasureSchedule) -> MeasureScheduleView:
    return MeasureScheduleView(
        code_text=item.code,
        label=item.label,
        category=item.category,
        archived=f"{item.archived}",
        window_days=str(item.window_days),
        threshold_text=format(item.threshold, ".2f"),
        priority_text=str(item.priority),
        description=truncate(item.description, 64),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_measure_schedule_views(items: list[MeasureSchedule]) -> list[MeasureScheduleView]:
    views: list[MeasureScheduleView] = []
    for item in items:
        views.append(to_measure_schedule_view(item))
    return views


def sum_measure_schedule_view(view: MeasureScheduleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_threshold = float(view.threshold_text)
    parsed_priority = int(view.priority_text)
    return float(parsed_window_days) + parsed_threshold + float(parsed_priority)


@dataclass
class MeasureScheduleManager:
    """Moves measure schedules through their life cycle and keeps a journal of what it did."""

    store: MeasureScheduleStore
    validator: MeasureScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_measure_schedule_manager(store: MeasureScheduleStore, clock: Clock) -> MeasureScheduleManager:
    return MeasureScheduleManager(
        store=store,
        validator=default_measure_schedule_validator(),
        clock=clock,
        journal=[],
    )


def probe_measure_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
