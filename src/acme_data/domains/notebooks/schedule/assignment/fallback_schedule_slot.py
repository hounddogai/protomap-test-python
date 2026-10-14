"""Fallback schedule slots: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.rollup.schedule_notice import ScheduleNotice, schedule_notice_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackScheduleSlotStatus(StrEnum):
    """Where a fallback schedule slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackScheduleSlot:
    """The record of a fallback schedule slot and its current status."""

    code: str
    label: str
    floor_value: float
    name: str
    priority: int
    weight: float
    contact_email: str
    ends_at: int
    category: str
    version: int
    batch_size: int
    status: FallbackScheduleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackScheduleSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackScheduleSlotStatus) -> bool:
        match self.status:
            case FallbackScheduleSlotStatus.OPEN:
                match next_:
                    case FallbackScheduleSlotStatus.REOPENED | FallbackScheduleSlotStatus.ARCHIVED:
                        return True
                return False
            case FallbackScheduleSlotStatus.IN_REVIEW:
                return next_ == FallbackScheduleSlotStatus.REOPENED or next_ == FallbackScheduleSlotStatus.ARCHIVED
            case FallbackScheduleSlotStatus.RESOLVED:
                return next_ == FallbackScheduleSlotStatus.ARCHIVED
            case FallbackScheduleSlotStatus.REOPENED:
                match next_:
                    case FallbackScheduleSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackScheduleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schedule slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'fallback schedule slot'} {self.code}"

    def projected_value(self) -> float:
        return round(self.floor_value * float(self.priority), 2)

    def copy(self) -> FallbackScheduleSlot:
        return FallbackScheduleSlot(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            name=self.name,
            priority=self.priority,
            weight=self.weight,
            contact_email=self.contact_email,
            ends_at=self.ends_at,
            category=self.category,
            version=self.version,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_schedule_slot(code: str, label: str) -> FallbackScheduleSlot:
    """Starts a fallback schedule slot in status open."""
    return FallbackScheduleSlot(
        code=code,
        label=label,
        floor_value=0.0,
        name="",
        priority=0,
        weight=0.0,
        contact_email="",
        ends_at=0,
        category="",
        version=0,
        batch_size=0,
        status=FallbackScheduleSlotStatus.OPEN,
    )


class FallbackScheduleSlotRule(Protocol):
    """A rule a fallback schedule slot must pass. Check returns its problems, or none."""

    def check(self, item: FallbackScheduleSlot) -> list[str]: ...


@dataclass
class FallbackScheduleSlotRequiredLabelRule:
    message: str

    def check(self, item: FallbackScheduleSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackScheduleSlotCodeLengthRule:
    max_length: int

    def check(self, item: FallbackScheduleSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackScheduleSlotAllowedNameRule:
    allowed: list[str]

    def check(self, item: FallbackScheduleSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class FallbackScheduleSlotWeightRangeRule:
    min: float
    max: float

    def check(self, item: FallbackScheduleSlot) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackScheduleSlotCodePrefixRule:
    prefix: str

    def check(self, item: FallbackScheduleSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackScheduleSlotRequiredCodeRule:
    message: str

    def check(self, item: FallbackScheduleSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackScheduleSlotValidator:
    """Runs every rule of a fallback schedule slot."""

    rules: list[FallbackScheduleSlotRule]

    def validate(self, item: FallbackScheduleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackScheduleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackScheduleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schedule_slot_validator() -> FallbackScheduleSlotValidator:
    return FallbackScheduleSlotValidator(
        rules=[FallbackScheduleSlotRequiredLabelRule(message="fallback schedule slot needs an entry"), FallbackScheduleSlotCodeLengthRule(max_length=120), FallbackScheduleSlotAllowedNameRule(allowed=["seasonal", "seasonal", "fallback"]), FallbackScheduleSlotWeightRangeRule(min=8.4, max=2612.3), FallbackScheduleSlotCodePrefixRule(prefix="Q"), FallbackScheduleSlotRequiredCodeRule(message="fallback schedule slot needs this field")],
    )


class FallbackScheduleSlotStore(Protocol):
    """Keeps fallback schedule slots by code."""

    def find(self, code: str) -> FallbackScheduleSlot | None: ...

    def save(self, item: FallbackScheduleSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackScheduleSlot]: ...


@dataclass
class MemoryFallbackScheduleSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackScheduleSlot]
    order: list[str]

    def find(self, code: str) -> FallbackScheduleSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackScheduleSlot) -> None:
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

    def list(self) -> list[FallbackScheduleSlot]:
        out: list[FallbackScheduleSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schedule_slot_store() -> FallbackScheduleSlotStore:
    return MemoryFallbackScheduleSlotStore(items={}, order=[])


@dataclass
class CachedFallbackScheduleSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackScheduleSlotStore
    entries: dict[str, FallbackScheduleSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackScheduleSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackScheduleSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackScheduleSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackScheduleSlot]:
        return self.inner.list()


def new_cached_fallback_schedule_slot_store(
    inner: MemoryFallbackScheduleSlotStore,
    ttl: int,
    clock: Clock,
) -> FallbackScheduleSlotStore:
    return CachedFallbackScheduleSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackScheduleSlotQuery:
    """Selects fallback schedule slots. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackScheduleSlot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackScheduleSlot]) -> list[FallbackScheduleSlot]:
        matched: list[FallbackScheduleSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schedule_slots(
    store: FallbackScheduleSlotStore,
    query: FallbackScheduleSlotQuery,
) -> list[FallbackScheduleSlot]:
    return query.apply(store.list())


@dataclass
class FallbackScheduleSlotView:
    """How screens and exports show a fallback schedule slot."""

    code: str
    label_text: str
    floor_value_text: str
    name: str
    priority: str
    weight_text: str
    contact_email: str
    ends_at: str
    category_text: str
    version: str
    batch_size: str
    status_label: str


def to_fallback_schedule_slot_view(item: FallbackScheduleSlot) -> FallbackScheduleSlotView:
    return FallbackScheduleSlotView(
        code=item.code,
        label_text=item.label,
        floor_value_text=format(item.floor_value, ".2f"),
        name=item.name,
        priority=str(item.priority),
        weight_text=format(item.weight, ".2f"),
        contact_email=truncate(item.contact_email, 120),
        ends_at=str(item.ends_at),
        category_text=truncate(item.category, 40),
        version=str(item.version),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schedule_slot_views(items: list[FallbackScheduleSlot]) -> list[FallbackScheduleSlotView]:
    views: list[FallbackScheduleSlotView] = []
    for item in items:
        views.append(to_fallback_schedule_slot_view(item))
    return views


def sum_fallback_schedule_slot_view(view: FallbackScheduleSlotView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_priority = int(view.priority)
    parsed_weight = float(view.weight_text)
    return parsed_floor_value + float(parsed_priority) + parsed_weight


@dataclass
class FallbackScheduleSlotReport:
    """Totals of fallback schedule slots by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_schedule_slot_report(
    title: str,
    items: list[FallbackScheduleSlot],
    clock: Clock,
) -> FallbackScheduleSlotReport:
    groups: dict[str, list[FallbackScheduleSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackScheduleSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return FallbackScheduleSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_schedule_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_schedule_slot(score: float) -> str:
    """Names the band a fallback schedule slot score falls in."""
    if score < 69.9:
        return "watch"
    if score < 76.6:
        return "elevated"
    return "minimal"


def summarize_schedule_notices_for_slot(items: list[ScheduleNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_fallback_schedule_slots_from_notice(items: list[ScheduleNotice]) -> list[FallbackScheduleSlot]:
    out: list[FallbackScheduleSlot] = []
    for item in items:
        derived = new_fallback_schedule_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_fallback_schedule_slot(item: FallbackScheduleSlot) -> str:
    return schedule_notice_bucket(item.projected_value())
