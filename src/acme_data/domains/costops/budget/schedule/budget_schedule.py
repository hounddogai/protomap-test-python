"""Budget schedules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BudgetScheduleStatus(StrEnum):
    """Where a budget schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetSchedule:
    """A budget schedule. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    updated_at: int
    ends_at: int
    segment: str
    status: BudgetScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetScheduleStatus) -> bool:
        match self.status:
            case BudgetScheduleStatus.PROPOSED:
                return next_ == BudgetScheduleStatus.APPROVED or next_ == BudgetScheduleStatus.REJECTED
            case BudgetScheduleStatus.APPROVED:
                return next_ == BudgetScheduleStatus.REJECTED or next_ == BudgetScheduleStatus.WITHDRAWN
            case BudgetScheduleStatus.REJECTED:
                match next_:
                    case BudgetScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(float(self.schema_version) + float(self.updated_at), 2)

    def copy(self) -> BudgetSchedule:
        return BudgetSchedule(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_budget_schedule(code: str, label: str) -> BudgetSchedule:
    """Starts a budget schedule in status proposed."""
    return BudgetSchedule(
        code=code,
        label=label,
        schema_version=0,
        updated_at=0,
        ends_at=0,
        segment="",
        status=BudgetScheduleStatus.PROPOSED,
    )


class BudgetScheduleRule(Protocol):
    """A rule a budget schedule must pass. Check returns its problems, or none."""

    def check(self, item: BudgetSchedule) -> list[str]: ...


@dataclass
class BudgetScheduleCodePrefixRule:
    prefix: str

    def check(self, item: BudgetSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetScheduleRequiredSegmentRule:
    message: str

    def check(self, item: BudgetSchedule) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetScheduleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BudgetSchedule) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetScheduleLabelLengthRule:
    max_length: int

    def check(self, item: BudgetSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetScheduleValidator:
    """Runs every rule of a budget schedule."""

    rules: list[BudgetScheduleRule]

    def validate(self, item: BudgetSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_schedule_validator() -> BudgetScheduleValidator:
    return BudgetScheduleValidator(
        rules=[BudgetScheduleCodePrefixRule(prefix="Q"), BudgetScheduleRequiredSegmentRule(message="budget schedule needs this field"), BudgetScheduleEndsAtRangeRule(min=16, max=1000), BudgetScheduleLabelLengthRule(max_length=80)],
    )


class BudgetScheduleStore(Protocol):
    """Keeps budget schedules by code."""

    def find(self, code: str) -> BudgetSchedule | None: ...

    def save(self, item: BudgetSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetSchedule]: ...


@dataclass
class MemoryBudgetScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetSchedule]
    order: list[str]

    def find(self, code: str) -> BudgetSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetSchedule) -> None:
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

    def list(self) -> list[BudgetSchedule]:
        out: list[BudgetSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_schedule_store() -> BudgetScheduleStore:
    return MemoryBudgetScheduleStore(items={}, order=[])


@dataclass
class CachedBudgetScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetScheduleStore
    entries: dict[str, BudgetSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetSchedule]:
        return self.inner.list()


def new_cached_budget_schedule_store(
    inner: MemoryBudgetScheduleStore,
    ttl: int,
    clock: Clock,
) -> BudgetScheduleStore:
    return CachedBudgetScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetScheduleQuery:
    """Selects budget schedules. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetSchedule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetSchedule]) -> list[BudgetSchedule]:
        matched: list[BudgetSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_schedules(store: BudgetScheduleStore, query: BudgetScheduleQuery) -> list[BudgetSchedule]:
    return query.apply(store.list())


@dataclass
class BudgetScheduleView:
    """How screens and exports show a budget schedule."""

    code: str
    label_text: str
    schema_version_text: str
    updated_at: str
    ends_at: str
    segment: str
    status_label: str


def to_budget_schedule_view(item: BudgetSchedule) -> BudgetScheduleView:
    return BudgetScheduleView(
        code=item.code,
        label_text=item.label,
        schema_version_text=str(item.schema_version),
        updated_at=str(item.updated_at),
        ends_at=str(item.ends_at),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_budget_schedule_views(items: list[BudgetSchedule]) -> list[BudgetScheduleView]:
    views: list[BudgetScheduleView] = []
    for item in items:
        views.append(to_budget_schedule_view(item))
    return views


def sum_budget_schedule_view(view: BudgetScheduleView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_updated_at = int(view.updated_at)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_schema_version) + float(parsed_updated_at) + float(parsed_ends_at)


@dataclass
class BudgetScheduleService:
    """Moves budget schedules through their life cycle and keeps a journal of what it did."""

    store: BudgetScheduleStore
    validator: BudgetScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_budget_schedule_service(store: BudgetScheduleStore, clock: Clock) -> BudgetScheduleService:
    return BudgetScheduleService(
        store=store,
        validator=default_budget_schedule_validator(),
        clock=clock,
        journal=[],
    )


def probe_budget_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def budget_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_budget_schedule_code(code: str) -> str:
    """Puts a budget schedule code in its canonical BS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BS-"):
        return clean
    return f"BS-{clean.replace(' ', '-')}"


def classify_budget_schedule(score: float) -> str:
    """Names the band a budget schedule score falls in."""
    if score < 26.2:
        return "elevated"
    if score < 53.2:
        return "low"
    return "critical"
