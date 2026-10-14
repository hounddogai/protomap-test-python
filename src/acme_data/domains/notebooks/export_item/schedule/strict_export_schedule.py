"""Strict export schedules: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.entry.snapshot_entry import SnapshotEntry, normalize_snapshot_entry_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictExportScheduleStatus(StrEnum):
    """Where a strict export schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictExportSchedule:
    """A strict export schedule. Its code is unique within a tenant."""

    code: str
    title: str
    sample_rate: float
    active: bool
    notes: str
    weight: float
    contact_email: str
    status: StrictExportScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExportScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictExportScheduleStatus) -> bool:
        match self.status:
            case StrictExportScheduleStatus.OPEN:
                match next_:
                    case StrictExportScheduleStatus.IN_REVIEW | StrictExportScheduleStatus.REOPENED:
                        return True
                return False
            case StrictExportScheduleStatus.IN_REVIEW:
                match next_:
                    case StrictExportScheduleStatus.ARCHIVED:
                        return True
                return False
            case StrictExportScheduleStatus.RESOLVED:
                return next_ == StrictExportScheduleStatus.REOPENED or next_ == StrictExportScheduleStatus.ARCHIVED
            case StrictExportScheduleStatus.REOPENED:
                match next_:
                    case StrictExportScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExportScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict export schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.weight - self.sample_rate, 2)

    def copy(self) -> StrictExportSchedule:
        return StrictExportSchedule(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            active=self.active,
            notes=self.notes,
            weight=self.weight,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_export_schedule(code: str, title: str) -> StrictExportSchedule:
    """Starts a strict export schedule in status open."""
    return StrictExportSchedule(
        code=code,
        title=title,
        sample_rate=0.0,
        active=False,
        notes="",
        weight=0.0,
        contact_email="",
        status=StrictExportScheduleStatus.OPEN,
    )


class StrictExportScheduleRule(Protocol):
    """A rule a strict export schedule must pass. Check returns its problems, or none."""

    def check(self, item: StrictExportSchedule) -> list[str]: ...


@dataclass
class StrictExportScheduleCodePrefixRule:
    prefix: str

    def check(self, item: StrictExportSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictExportScheduleRequiredCodeRule:
    message: str

    def check(self, item: StrictExportSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportScheduleContactEmailLengthRule:
    max_length: int

    def check(self, item: StrictExportSchedule) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExportScheduleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictExportSchedule) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictExportScheduleRequiredTitleRule:
    message: str

    def check(self, item: StrictExportSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportScheduleValidator:
    """Runs every rule of a strict export schedule."""

    rules: list[StrictExportScheduleRule]

    def validate(self, item: StrictExportSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictExportSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExportSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_export_schedule_validator() -> StrictExportScheduleValidator:
    return StrictExportScheduleValidator(
        rules=[StrictExportScheduleCodePrefixRule(prefix="ACM"), StrictExportScheduleRequiredCodeRule(message="strict export schedule needs this field"), StrictExportScheduleContactEmailLengthRule(max_length=3600), StrictExportScheduleSampleRateRangeRule(min=0.4, max=4258.5), StrictExportScheduleRequiredTitleRule(message="strict export schedule needs a value")],
    )


class StrictExportScheduleStore(Protocol):
    """Keeps strict export schedules by code."""

    def find(self, code: str) -> StrictExportSchedule | None: ...

    def save(self, item: StrictExportSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExportSchedule]: ...


@dataclass
class MemoryStrictExportScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExportSchedule]
    order: list[str]

    def find(self, code: str) -> StrictExportSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExportSchedule) -> None:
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

    def list(self) -> list[StrictExportSchedule]:
        out: list[StrictExportSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_export_schedule_store() -> StrictExportScheduleStore:
    return MemoryStrictExportScheduleStore(items={}, order=[])


@dataclass
class CachedStrictExportScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExportScheduleStore
    entries: dict[str, StrictExportSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExportSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExportSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExportSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExportSchedule]:
        return self.inner.list()


def new_cached_strict_export_schedule_store(
    inner: MemoryStrictExportScheduleStore,
    ttl: int,
    clock: Clock,
) -> StrictExportScheduleStore:
    return CachedStrictExportScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExportScheduleQuery:
    """Selects strict export schedules. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExportSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExportSchedule]) -> list[StrictExportSchedule]:
        matched: list[StrictExportSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_export_schedules(
    store: StrictExportScheduleStore,
    query: StrictExportScheduleQuery,
) -> list[StrictExportSchedule]:
    return query.apply(store.list())


@dataclass
class StrictExportScheduleView:
    """How screens and exports show a strict export schedule."""

    code: str
    title: str
    sample_rate_text: str
    active: str
    notes_text: str
    weight: str
    contact_email: str
    status_label: str


def to_strict_export_schedule_view(item: StrictExportSchedule) -> StrictExportScheduleView:
    return StrictExportScheduleView(
        code=truncate(item.code, 64),
        title=item.title,
        sample_rate_text=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        notes_text=item.notes,
        weight=format(item.weight, ".2f"),
        contact_email=truncate(item.contact_email, 80),
        status_label=f"{item.status}".upper(),
    )


def to_strict_export_schedule_views(items: list[StrictExportSchedule]) -> list[StrictExportScheduleView]:
    views: list[StrictExportScheduleView] = []
    for item in items:
        views.append(to_strict_export_schedule_view(item))
    return views


def sum_strict_export_schedule_view(view: StrictExportScheduleView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_weight = float(view.weight)
    return parsed_sample_rate + parsed_weight


@dataclass
class StrictExportScheduleReport:
    """Totals of strict export schedules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_export_schedule_report(
    title: str,
    items: list[StrictExportSchedule],
    clock: Clock,
) -> StrictExportScheduleReport:
    groups: dict[str, list[StrictExportSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictExportSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return StrictExportScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_export_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-export-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_export_schedule_code(code: str) -> str:
    """Puts a strict export schedule code in its canonical SES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SES-"):
        return clean
    return f"SES-{clean.replace(' ', '-')}"


def summarize_snapshot_entries_for_schedule(items: list[SnapshotEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_strict_export_schedules_from_entry(items: list[SnapshotEntry]) -> list[StrictExportSchedule]:
    out: list[StrictExportSchedule] = []
    for item in items:
        derived = new_strict_export_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_strict_export_schedule(item: StrictExportSchedule) -> str:
    return normalize_snapshot_entry_code(item.code)
