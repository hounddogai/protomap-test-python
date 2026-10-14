"""Scheduled schedule milestones: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledScheduleMilestoneStatus(StrEnum):
    """Where a scheduled schedule milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledScheduleMilestone:
    """A scheduled schedule milestone. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    retries: int
    budget: float
    notes: str
    grace_days: int
    currency: str
    feature_name: str
    source: str
    row_count: int
    status: ScheduledScheduleMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledScheduleMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledScheduleMilestoneStatus) -> bool:
        match self.status:
            case ScheduledScheduleMilestoneStatus.IDLE:
                match next_:
                    case ScheduledScheduleMilestoneStatus.WARMING:
                        return True
                return False
            case ScheduledScheduleMilestoneStatus.WARMING:
                return next_ == ScheduledScheduleMilestoneStatus.READY or next_ == ScheduledScheduleMilestoneStatus.STOPPED
            case ScheduledScheduleMilestoneStatus.READY:
                return next_ == ScheduledScheduleMilestoneStatus.DRAINING or next_ == ScheduledScheduleMilestoneStatus.STOPPED
            case ScheduledScheduleMilestoneStatus.DRAINING:
                match next_:
                    case ScheduledScheduleMilestoneStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledScheduleMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) - float(self.retries), 2)

    def copy(self) -> ScheduledScheduleMilestone:
        return ScheduledScheduleMilestone(
            code=self.code,
            name=self.name,
            approved=self.approved,
            retries=self.retries,
            budget=self.budget,
            notes=self.notes,
            grace_days=self.grace_days,
            currency=self.currency,
            feature_name=self.feature_name,
            source=self.source,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_schedule_milestone(code: str, name: str) -> ScheduledScheduleMilestone:
    """Starts a scheduled schedule milestone in status idle."""
    return ScheduledScheduleMilestone(
        code=code,
        name=name,
        approved=False,
        retries=0,
        budget=0.0,
        notes="",
        grace_days=0,
        currency="",
        feature_name="",
        source="",
        row_count=0,
        status=ScheduledScheduleMilestoneStatus.IDLE,
    )


class ScheduledScheduleMilestoneRule(Protocol):
    """A rule a scheduled schedule milestone must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledScheduleMilestone) -> list[str]: ...


@dataclass
class ScheduledScheduleMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ScheduledScheduleMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledScheduleMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledScheduleMilestone) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledScheduleMilestoneRequiredCurrencyRule:
    message: str

    def check(self, item: ScheduledScheduleMilestone) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledScheduleMilestoneNotesLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleMilestone) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleMilestoneValidator:
    """Runs every rule of a scheduled schedule milestone."""

    rules: list[ScheduledScheduleMilestoneRule]

    def validate(self, item: ScheduledScheduleMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledScheduleMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledScheduleMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_milestone_validator() -> ScheduledScheduleMilestoneValidator:
    return ScheduledScheduleMilestoneValidator(
        rules=[ScheduledScheduleMilestoneRequiredCodeRule(message="scheduled schedule milestone needs an entry"), ScheduledScheduleMilestoneRetriesRangeRule(min=32, max=120), ScheduledScheduleMilestoneRequiredCurrencyRule(message="scheduled schedule milestone needs a value"), ScheduledScheduleMilestoneNotesLengthRule(max_length=86400)],
    )


class ScheduledScheduleMilestoneStore(Protocol):
    """Keeps scheduled schedule milestones by code."""

    def find(self, code: str) -> ScheduledScheduleMilestone | None: ...

    def save(self, item: ScheduledScheduleMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledScheduleMilestone]: ...


@dataclass
class MemoryScheduledScheduleMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledScheduleMilestone]
    order: list[str]

    def find(self, code: str) -> ScheduledScheduleMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledScheduleMilestone) -> None:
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

    def list(self) -> list[ScheduledScheduleMilestone]:
        out: list[ScheduledScheduleMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schedule_milestone_store() -> ScheduledScheduleMilestoneStore:
    return MemoryScheduledScheduleMilestoneStore(items={}, order=[])


@dataclass
class CachedScheduledScheduleMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledScheduleMilestoneStore
    entries: dict[str, ScheduledScheduleMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledScheduleMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledScheduleMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledScheduleMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledScheduleMilestone]:
        return self.inner.list()


def new_cached_scheduled_schedule_milestone_store(
    inner: MemoryScheduledScheduleMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ScheduledScheduleMilestoneStore:
    return CachedScheduledScheduleMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledScheduleMilestoneQuery:
    """Selects scheduled schedule milestones. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledScheduleMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledScheduleMilestone]) -> list[ScheduledScheduleMilestone]:
        matched: list[ScheduledScheduleMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schedule_milestones(
    store: ScheduledScheduleMilestoneStore,
    query: ScheduledScheduleMilestoneQuery,
) -> list[ScheduledScheduleMilestone]:
    return query.apply(store.list())


@dataclass
class ScheduledScheduleMilestoneView:
    """How screens and exports show a scheduled schedule milestone."""

    code: str
    name: str
    approved: str
    retries_text: str
    budget_text: str
    notes_text: str
    grace_days: str
    currency: str
    feature_name_text: str
    source: str
    row_count: str
    status_label: str


def to_scheduled_schedule_milestone_view(item: ScheduledScheduleMilestone) -> ScheduledScheduleMilestoneView:
    return ScheduledScheduleMilestoneView(
        code=item.code,
        name=item.name,
        approved=f"{item.approved}",
        retries_text=str(item.retries),
        budget_text=format(item.budget, ".2f"),
        notes_text=item.notes,
        grace_days=str(item.grace_days),
        currency=item.currency,
        feature_name_text=truncate(item.feature_name, 40),
        source=item.source,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schedule_milestone_views(
    items: list[ScheduledScheduleMilestone],
) -> list[ScheduledScheduleMilestoneView]:
    views: list[ScheduledScheduleMilestoneView] = []
    for item in items:
        views.append(to_scheduled_schedule_milestone_view(item))
    return views


def sum_scheduled_schedule_milestone_view(view: ScheduledScheduleMilestoneView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_budget = float(view.budget_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_retries) + parsed_budget + float(parsed_grace_days)


@dataclass
class ScheduledScheduleMilestoneReport:
    """Totals of scheduled schedule milestones by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_scheduled_schedule_milestone_report(
    title: str,
    items: list[ScheduledScheduleMilestone],
    clock: Clock,
) -> ScheduledScheduleMilestoneReport:
    groups: dict[str, list[ScheduledScheduleMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledScheduleMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ScheduledScheduleMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledScheduleMilestoneCoordinator:
    """Moves scheduled schedule milestones through their life cycle and keeps a journal of what it did."""

    store: ScheduledScheduleMilestoneStore
    validator: ScheduledScheduleMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledScheduleMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledScheduleMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_scheduled_schedule_milestone_coordinator(
    store: ScheduledScheduleMilestoneStore,
    clock: Clock,
) -> ScheduledScheduleMilestoneCoordinator:
    return ScheduledScheduleMilestoneCoordinator(
        store=store,
        validator=default_scheduled_schedule_milestone_validator(),
        clock=clock,
        journal=[],
    )


def merge_scheduled_schedule_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_scheduled_schedule_milestone_code(code: str) -> str:
    """Puts a scheduled schedule milestone code in its canonical SSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSM-"):
        return clean
    return f"SSM-{clean.replace(' ', '-')}"


def scheduled_schedule_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
