"""Guardrail windows: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.manifests.variant_group import VariantGroup
from acme_data.domains.experimentation.variant.manifests.variant_preference import variant_preference_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailWindowStatus(StrEnum):
    """Where a guardrail window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailWindow:
    """A guardrail window. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    priority: int
    column: str
    updated_at: int
    margin: float
    checksum: str
    region: str
    timezone: str
    status: GuardrailWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailWindowStatus) -> bool:
        match self.status:
            case GuardrailWindowStatus.PLANNED:
                match next_:
                    case GuardrailWindowStatus.SCHEDULED:
                        return True
                return False
            case GuardrailWindowStatus.SCHEDULED:
                return next_ == GuardrailWindowStatus.IN_PROGRESS or next_ == GuardrailWindowStatus.CANCELLED
            case GuardrailWindowStatus.IN_PROGRESS:
                match next_:
                    case GuardrailWindowStatus.COMPLETED | GuardrailWindowStatus.CANCELLED:
                        return True
                return False
            case GuardrailWindowStatus.COMPLETED:
                match next_:
                    case GuardrailWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.updated_at) + self.margin, 2)

    def copy(self) -> GuardrailWindow:
        return GuardrailWindow(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            priority=self.priority,
            column=self.column,
            updated_at=self.updated_at,
            margin=self.margin,
            checksum=self.checksum,
            region=self.region,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_guardrail_window(code: str, name: str) -> GuardrailWindow:
    """Starts a guardrail window in status planned."""
    return GuardrailWindow(
        code=code,
        name=name,
        null_ratio=0.0,
        priority=0,
        column="",
        updated_at=0,
        margin=0.0,
        checksum="",
        region="",
        timezone="",
        status=GuardrailWindowStatus.PLANNED,
    )


class GuardrailWindowRule(Protocol):
    """A rule a guardrail window must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailWindow) -> list[str]: ...


@dataclass
class GuardrailWindowNameLengthRule:
    max_length: int

    def check(self, item: GuardrailWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailWindowPriorityRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailWindow) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailWindowCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailWindowValidator:
    """Runs every rule of a guardrail window."""

    rules: list[GuardrailWindowRule]

    def validate(self, item: GuardrailWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_window_validator() -> GuardrailWindowValidator:
    return GuardrailWindowValidator(
        rules=[GuardrailWindowNameLengthRule(max_length=64), GuardrailWindowPriorityRangeRule(min=16, max=64), GuardrailWindowCodeLengthRule(max_length=80)],
    )


class GuardrailWindowStore(Protocol):
    """Keeps guardrail windows by code."""

    def find(self, code: str) -> GuardrailWindow | None: ...

    def save(self, item: GuardrailWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailWindow]: ...


@dataclass
class MemoryGuardrailWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailWindow]
    order: list[str]

    def find(self, code: str) -> GuardrailWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailWindow) -> None:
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

    def list(self) -> list[GuardrailWindow]:
        out: list[GuardrailWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_window_store() -> GuardrailWindowStore:
    return MemoryGuardrailWindowStore(items={}, order=[])


@dataclass
class CachedGuardrailWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailWindowStore
    entries: dict[str, GuardrailWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailWindow]:
        return self.inner.list()


def new_cached_guardrail_window_store(
    inner: MemoryGuardrailWindowStore,
    ttl: int,
    clock: Clock,
) -> GuardrailWindowStore:
    return CachedGuardrailWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailWindowQuery:
    """Selects guardrail windows. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailWindow]) -> list[GuardrailWindow]:
        matched: list[GuardrailWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_windows(store: GuardrailWindowStore, query: GuardrailWindowQuery) -> list[GuardrailWindow]:
    return query.apply(store.list())


@dataclass
class GuardrailWindowReport:
    """Totals of guardrail windows by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_guardrail_window_report(title: str, items: list[GuardrailWindow], clock: Clock) -> GuardrailWindowReport:
    groups: dict[str, list[GuardrailWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return GuardrailWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailWindowManager:
    """Moves guardrail windows through their life cycle and keeps a journal of what it did."""

    store: GuardrailWindowStore
    validator: GuardrailWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail window {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_guardrail_window_manager(store: GuardrailWindowStore, clock: Clock) -> GuardrailWindowManager:
    return GuardrailWindowManager(
        store=store,
        validator=default_guardrail_window_validator(),
        clock=clock,
        journal=[],
    )


def classify_guardrail_window(score: float) -> str:
    """Names the band a guardrail window score falls in."""
    if score < 18.2:
        return "low"
    if score < 45.1:
        return "ok"
    return "watch"


def guardrail_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_variant_groups_for_window(items: list[VariantGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_guardrail_windows_from_group(items: list[VariantGroup]) -> list[GuardrailWindow]:
    out: list[GuardrailWindow] = []
    for item in items:
        derived = new_guardrail_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_guardrail_window(item: GuardrailWindow) -> float:
    return variant_preference_weight(5, True)
