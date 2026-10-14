"""Scheduled quarantine baselines: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledQuarantineBaselineStatus(StrEnum):
    """Where a scheduled quarantine baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledQuarantineBaseline:
    """A scheduled quarantine baseline. Its code is unique within a tenant."""

    code: str
    label: str
    timezone: str
    updated_at: int
    duration_minutes: int
    owner_id: str
    status: ScheduledQuarantineBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineBaselineStatus) -> bool:
        match self.status:
            case ScheduledQuarantineBaselineStatus.NEW:
                match next_:
                    case ScheduledQuarantineBaselineStatus.QUEUED | ScheduledQuarantineBaselineStatus.RUNNING:
                        return True
                return False
            case ScheduledQuarantineBaselineStatus.QUEUED:
                return next_ == ScheduledQuarantineBaselineStatus.RUNNING or next_ == ScheduledQuarantineBaselineStatus.FAILED
            case ScheduledQuarantineBaselineStatus.RUNNING:
                match next_:
                    case ScheduledQuarantineBaselineStatus.DONE:
                        return True
                return False
            case ScheduledQuarantineBaselineStatus.DONE:
                return next_ == ScheduledQuarantineBaselineStatus.FAILED
        return False

    def move_to(self, next_: ScheduledQuarantineBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) - float(self.duration_minutes), 2)

    def copy(self) -> ScheduledQuarantineBaseline:
        return ScheduledQuarantineBaseline(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            updated_at=self.updated_at,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_quarantine_baseline(code: str, label: str) -> ScheduledQuarantineBaseline:
    """Starts a scheduled quarantine baseline in status new."""
    return ScheduledQuarantineBaseline(
        code=code,
        label=label,
        timezone="",
        updated_at=0,
        duration_minutes=0,
        owner_id="",
        status=ScheduledQuarantineBaselineStatus.NEW,
    )


class ScheduledQuarantineBaselineRule(Protocol):
    """A rule a scheduled quarantine baseline must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQuarantineBaseline) -> list[str]: ...


@dataclass
class ScheduledQuarantineBaselineDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledQuarantineBaseline) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ScheduledQuarantineBaselineRequiredCodeRule:
    message: str

    def check(self, item: ScheduledQuarantineBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQuarantineBaselineRequiredLabelRule:
    message: str

    def check(self, item: ScheduledQuarantineBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQuarantineBaselineCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineBaselineOwnerIdLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineBaseline) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineBaselineValidator:
    """Runs every rule of a scheduled quarantine baseline."""

    rules: list[ScheduledQuarantineBaselineRule]

    def validate(self, item: ScheduledQuarantineBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledQuarantineBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQuarantineBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_quarantine_baseline_validator() -> ScheduledQuarantineBaselineValidator:
    return ScheduledQuarantineBaselineValidator(
        rules=[ScheduledQuarantineBaselineDurationMinutesRangeRule(min=16, max=16), ScheduledQuarantineBaselineRequiredCodeRule(message="scheduled quarantine baseline needs a value"), ScheduledQuarantineBaselineRequiredLabelRule(message="scheduled quarantine baseline needs a value"), ScheduledQuarantineBaselineCodeLengthRule(max_length=3600), ScheduledQuarantineBaselineOwnerIdLengthRule(max_length=1000)],
    )


class ScheduledQuarantineBaselineStore(Protocol):
    """Keeps scheduled quarantine baselines by code."""

    def find(self, code: str) -> ScheduledQuarantineBaseline | None: ...

    def save(self, item: ScheduledQuarantineBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQuarantineBaseline]: ...


@dataclass
class MemoryScheduledQuarantineBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQuarantineBaseline]
    order: list[str]

    def find(self, code: str) -> ScheduledQuarantineBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQuarantineBaseline) -> None:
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

    def list(self) -> list[ScheduledQuarantineBaseline]:
        out: list[ScheduledQuarantineBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_quarantine_baseline_store() -> ScheduledQuarantineBaselineStore:
    return MemoryScheduledQuarantineBaselineStore(items={}, order=[])


@dataclass
class CachedScheduledQuarantineBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQuarantineBaselineStore
    entries: dict[str, ScheduledQuarantineBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQuarantineBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQuarantineBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQuarantineBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQuarantineBaseline]:
        return self.inner.list()


def new_cached_scheduled_quarantine_baseline_store(
    inner: MemoryScheduledQuarantineBaselineStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQuarantineBaselineStore:
    return CachedScheduledQuarantineBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQuarantineBaselineQuery:
    """Selects scheduled quarantine baselines. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQuarantineBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQuarantineBaseline]) -> list[ScheduledQuarantineBaseline]:
        matched: list[ScheduledQuarantineBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_quarantine_baselines(
    store: ScheduledQuarantineBaselineStore,
    query: ScheduledQuarantineBaselineQuery,
) -> list[ScheduledQuarantineBaseline]:
    return query.apply(store.list())


@dataclass
class ScheduledQuarantineBaselineView:
    """How screens and exports show a scheduled quarantine baseline."""

    code: str
    label: str
    timezone_text: str
    updated_at: str
    duration_minutes_text: str
    owner_id: str
    status_label: str


def to_scheduled_quarantine_baseline_view(item: ScheduledQuarantineBaseline) -> ScheduledQuarantineBaselineView:
    return ScheduledQuarantineBaselineView(
        code=item.code,
        label=item.label,
        timezone_text=item.timezone,
        updated_at=str(item.updated_at),
        duration_minutes_text=str(item.duration_minutes),
        owner_id=truncate(item.owner_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_quarantine_baseline_views(
    items: list[ScheduledQuarantineBaseline],
) -> list[ScheduledQuarantineBaselineView]:
    views: list[ScheduledQuarantineBaselineView] = []
    for item in items:
        views.append(to_scheduled_quarantine_baseline_view(item))
    return views


def sum_scheduled_quarantine_baseline_view(view: ScheduledQuarantineBaselineView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_updated_at) + float(parsed_duration_minutes)


@dataclass
class ScheduledQuarantineBaselineReport:
    """Totals of scheduled quarantine baselines by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_quarantine_baseline_report(
    title: str,
    items: list[ScheduledQuarantineBaseline],
    clock: Clock,
) -> ScheduledQuarantineBaselineReport:
    groups: dict[str, list[ScheduledQuarantineBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledQuarantineBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ScheduledQuarantineBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledQuarantineBaselineService:
    """Moves scheduled quarantine baselines through their life cycle and keeps a journal of what it did."""

    store: ScheduledQuarantineBaselineStore
    validator: ScheduledQuarantineBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQuarantineBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQuarantineBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_quarantine_baseline_service(
    store: ScheduledQuarantineBaselineStore,
    clock: Clock,
) -> ScheduledQuarantineBaselineService:
    return ScheduledQuarantineBaselineService(
        store=store,
        validator=default_scheduled_quarantine_baseline_validator(),
        clock=clock,
        journal=[],
    )


def normalize_scheduled_quarantine_baseline_code(code: str) -> str:
    """Puts a scheduled quarantine baseline code in its canonical SQB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQB-"):
        return clean
    return f"SQB-{clean.replace(' ', '-')}"


def scheduled_quarantine_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
