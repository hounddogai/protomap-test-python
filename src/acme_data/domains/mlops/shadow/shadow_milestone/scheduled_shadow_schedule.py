"""Scheduled shadow schedules: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_plan.global_shadow_adjustment import global_shadow_adjustment_bucket
from acme_data.domains.mlops.shadow.shadow_plan.shadow_policy import ShadowPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledShadowScheduleStatus(StrEnum):
    """Where a scheduled shadow schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledShadowSchedule:
    """A scheduled shadow schedule as the shadow team keeps it."""

    code: str
    title: str
    created_at: int
    sequence: int
    feature_name: str
    row_count: int
    notes: str
    bytes_scanned: int
    status: ScheduledShadowScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledShadowScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledShadowScheduleStatus) -> bool:
        match self.status:
            case ScheduledShadowScheduleStatus.DRAFT:
                return next_ == ScheduledShadowScheduleStatus.SUSPENDED or next_ == ScheduledShadowScheduleStatus.CLOSED
            case ScheduledShadowScheduleStatus.PENDING:
                match next_:
                    case ScheduledShadowScheduleStatus.ACTIVE | ScheduledShadowScheduleStatus.SUSPENDED:
                        return True
                return False
            case ScheduledShadowScheduleStatus.ACTIVE:
                return next_ == ScheduledShadowScheduleStatus.SUSPENDED or next_ == ScheduledShadowScheduleStatus.CLOSED
            case ScheduledShadowScheduleStatus.SUSPENDED:
                match next_:
                    case ScheduledShadowScheduleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledShadowScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled shadow schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.sequence), 2)

    def copy(self) -> ScheduledShadowSchedule:
        return ScheduledShadowSchedule(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            sequence=self.sequence,
            feature_name=self.feature_name,
            row_count=self.row_count,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_shadow_schedule(code: str, title: str) -> ScheduledShadowSchedule:
    """Starts a scheduled shadow schedule in status draft."""
    return ScheduledShadowSchedule(
        code=code,
        title=title,
        created_at=0,
        sequence=0,
        feature_name="",
        row_count=0,
        notes="",
        bytes_scanned=0,
        status=ScheduledShadowScheduleStatus.DRAFT,
    )


class ScheduledShadowScheduleRule(Protocol):
    """A rule a scheduled shadow schedule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledShadowSchedule) -> list[str]: ...


@dataclass
class ScheduledShadowScheduleAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: ScheduledShadowSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is stale"]
        return []


@dataclass
class ScheduledShadowScheduleTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledShadowSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledShadowScheduleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledShadowSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledShadowScheduleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledShadowSchedule) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ScheduledShadowScheduleRequiredTitleRule:
    message: str

    def check(self, item: ScheduledShadowSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledShadowScheduleValidator:
    """Runs every rule of a scheduled shadow schedule."""

    rules: list[ScheduledShadowScheduleRule]

    def validate(self, item: ScheduledShadowSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledShadowSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledShadowSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_shadow_schedule_validator() -> ScheduledShadowScheduleValidator:
    return ScheduledShadowScheduleValidator(
        rules=[ScheduledShadowScheduleAllowedFeatureNameRule(allowed=["global", "default", "tiered"]), ScheduledShadowScheduleTitleLengthRule(max_length=3600), ScheduledShadowScheduleCodePrefixRule(prefix="REF"), ScheduledShadowScheduleBytesScannedRangeRule(min=64, max=255), ScheduledShadowScheduleRequiredTitleRule(message="scheduled shadow schedule needs an entry")],
    )


class ScheduledShadowScheduleStore(Protocol):
    """Keeps scheduled shadow schedules by code."""

    def find(self, code: str) -> ScheduledShadowSchedule | None: ...

    def save(self, item: ScheduledShadowSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledShadowSchedule]: ...


@dataclass
class MemoryScheduledShadowScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledShadowSchedule]
    order: list[str]

    def find(self, code: str) -> ScheduledShadowSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledShadowSchedule) -> None:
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

    def list(self) -> list[ScheduledShadowSchedule]:
        out: list[ScheduledShadowSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_shadow_schedule_store() -> ScheduledShadowScheduleStore:
    return MemoryScheduledShadowScheduleStore(items={}, order=[])


@dataclass
class CachedScheduledShadowScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledShadowScheduleStore
    entries: dict[str, ScheduledShadowSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledShadowSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledShadowSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledShadowSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledShadowSchedule]:
        return self.inner.list()


def new_cached_scheduled_shadow_schedule_store(
    inner: MemoryScheduledShadowScheduleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledShadowScheduleStore:
    return CachedScheduledShadowScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledShadowScheduleQuery:
    """Selects scheduled shadow schedules. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledShadowSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledShadowSchedule]) -> list[ScheduledShadowSchedule]:
        matched: list[ScheduledShadowSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_shadow_schedules(
    store: ScheduledShadowScheduleStore,
    query: ScheduledShadowScheduleQuery,
) -> list[ScheduledShadowSchedule]:
    return query.apply(store.list())


@dataclass
class ScheduledShadowScheduleView:
    """How screens and exports show a scheduled shadow schedule."""

    code_text: str
    title_text: str
    created_at: str
    sequence: str
    feature_name: str
    row_count_text: str
    notes_text: str
    bytes_scanned: str
    status_label: str


def to_scheduled_shadow_schedule_view(item: ScheduledShadowSchedule) -> ScheduledShadowScheduleView:
    return ScheduledShadowScheduleView(
        code_text=item.code,
        title_text=item.title,
        created_at=str(item.created_at),
        sequence=str(item.sequence),
        feature_name=item.feature_name,
        row_count_text=str(item.row_count),
        notes_text=item.notes,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_shadow_schedule_views(items: list[ScheduledShadowSchedule]) -> list[ScheduledShadowScheduleView]:
    views: list[ScheduledShadowScheduleView] = []
    for item in items:
        views.append(to_scheduled_shadow_schedule_view(item))
    return views


def sum_scheduled_shadow_schedule_view(view: ScheduledShadowScheduleView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_sequence = int(view.sequence)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_created_at) + float(parsed_sequence) + float(parsed_row_count)


@dataclass
class ScheduledShadowScheduleWorkflow:
    """Moves scheduled shadow schedules through their life cycle and keeps a journal of what it did."""

    store: ScheduledShadowScheduleStore
    validator: ScheduledShadowScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled shadow schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledShadowScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled shadow schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledShadowScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_shadow_schedule_workflow(
    store: ScheduledShadowScheduleStore,
    clock: Clock,
) -> ScheduledShadowScheduleWorkflow:
    return ScheduledShadowScheduleWorkflow(
        store=store,
        validator=default_scheduled_shadow_schedule_validator(),
        clock=clock,
        journal=[],
    )


def probe_scheduled_shadow_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-shadow-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_shadow_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_shadow_policies_for_schedule(items: list[ShadowPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_shadow_schedules_from_policy(items: list[ShadowPolicy]) -> list[ScheduledShadowSchedule]:
    out: list[ScheduledShadowSchedule] = []
    for item in items:
        derived = new_scheduled_shadow_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_scheduled_shadow_schedule(item: ScheduledShadowSchedule) -> str:
    return global_shadow_adjustment_bucket(item.adjusted_volume())
