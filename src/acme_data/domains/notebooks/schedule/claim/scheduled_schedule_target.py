"""Scheduled schedule targets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ScheduledScheduleTargetStatus(StrEnum):
    """Where a scheduled schedule target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledScheduleTarget:
    """One scheduled schedule target, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    revision: int
    rate: float
    dataset_id: str
    tags: list[str]
    status: ScheduledScheduleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledScheduleTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledScheduleTargetStatus) -> bool:
        match self.status:
            case ScheduledScheduleTargetStatus.PROPOSED:
                return next_ == ScheduledScheduleTargetStatus.REJECTED
            case ScheduledScheduleTargetStatus.APPROVED:
                match next_:
                    case ScheduledScheduleTargetStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledScheduleTargetStatus.REJECTED:
                return next_ == ScheduledScheduleTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledScheduleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(self.rate + float(self.revision), 2)

    def copy(self) -> ScheduledScheduleTarget:
        return ScheduledScheduleTarget(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            revision=self.revision,
            rate=self.rate,
            dataset_id=self.dataset_id,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_schedule_target(code: str, title: str) -> ScheduledScheduleTarget:
    """Starts a scheduled schedule target in status proposed."""
    return ScheduledScheduleTarget(
        code=code,
        title=title,
        threshold=0.0,
        revision=0,
        rate=0.0,
        dataset_id="",
        tags=[],
        status=ScheduledScheduleTargetStatus.PROPOSED,
    )


class ScheduledScheduleTargetRule(Protocol):
    """A rule a scheduled schedule target must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledScheduleTarget) -> list[str]: ...


@dataclass
class ScheduledScheduleTargetAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: ScheduledScheduleTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is duplicated"]
        return []


@dataclass
class ScheduledScheduleTargetTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleTargetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledScheduleTarget) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledScheduleTargetValidator:
    """Runs every rule of a scheduled schedule target."""

    rules: list[ScheduledScheduleTargetRule]

    def validate(self, item: ScheduledScheduleTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledScheduleTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledScheduleTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_target_validator() -> ScheduledScheduleTargetValidator:
    return ScheduledScheduleTargetValidator(
        rules=[ScheduledScheduleTargetAllowedDatasetIdRule(allowed=["fallback"]), ScheduledScheduleTargetTitleLengthRule(max_length=3600), ScheduledScheduleTargetRevisionRangeRule(min=64, max=120)],
    )


class ScheduledScheduleTargetStore(Protocol):
    """Keeps scheduled schedule targets by code."""

    def find(self, code: str) -> ScheduledScheduleTarget | None: ...

    def save(self, item: ScheduledScheduleTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledScheduleTarget]: ...


@dataclass
class MemoryScheduledScheduleTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledScheduleTarget]
    order: list[str]

    def find(self, code: str) -> ScheduledScheduleTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledScheduleTarget) -> None:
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

    def list(self) -> list[ScheduledScheduleTarget]:
        out: list[ScheduledScheduleTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schedule_target_store() -> ScheduledScheduleTargetStore:
    return MemoryScheduledScheduleTargetStore(items={}, order=[])


@dataclass
class CachedScheduledScheduleTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledScheduleTargetStore
    entries: dict[str, ScheduledScheduleTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledScheduleTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledScheduleTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledScheduleTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledScheduleTarget]:
        return self.inner.list()


def new_cached_scheduled_schedule_target_store(
    inner: MemoryScheduledScheduleTargetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledScheduleTargetStore:
    return CachedScheduledScheduleTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledScheduleTargetQuery:
    """Selects scheduled schedule targets. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledScheduleTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledScheduleTarget]) -> list[ScheduledScheduleTarget]:
        matched: list[ScheduledScheduleTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schedule_targets(
    store: ScheduledScheduleTargetStore,
    query: ScheduledScheduleTargetQuery,
) -> list[ScheduledScheduleTarget]:
    return query.apply(store.list())


@dataclass
class ScheduledScheduleTargetManager:
    """Moves scheduled schedule targets through their life cycle and keeps a journal of what it did."""

    store: ScheduledScheduleTargetStore
    validator: ScheduledScheduleTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledScheduleTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledScheduleTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_scheduled_schedule_target_manager(
    store: ScheduledScheduleTargetStore,
    clock: Clock,
) -> ScheduledScheduleTargetManager:
    return ScheduledScheduleTargetManager(
        store=store,
        validator=default_scheduled_schedule_target_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_schedule_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_schedule_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def scheduled_schedule_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
