"""Scheduled schedule rollups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledScheduleRollupStatus(StrEnum):
    """Where a scheduled schedule rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledScheduleRollup:
    """A scheduled schedule rollup. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    external_ref: str
    grace_days: int
    window_days: int
    sample_rate: float
    country: str
    batch_size: int
    threshold: float
    row_count: int
    status: ScheduledScheduleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledScheduleRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledScheduleRollupStatus) -> bool:
        match self.status:
            case ScheduledScheduleRollupStatus.REQUESTED:
                match next_:
                    case ScheduledScheduleRollupStatus.GRANTED:
                        return True
                return False
            case ScheduledScheduleRollupStatus.GRANTED:
                return next_ == ScheduledScheduleRollupStatus.EXPIRED
            case ScheduledScheduleRollupStatus.REVOKED:
                match next_:
                    case ScheduledScheduleRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledScheduleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.row_count) * float(self.schema_version), 2)

    def copy(self) -> ScheduledScheduleRollup:
        return ScheduledScheduleRollup(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            window_days=self.window_days,
            sample_rate=self.sample_rate,
            country=self.country,
            batch_size=self.batch_size,
            threshold=self.threshold,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_schedule_rollup(code: str, label: str) -> ScheduledScheduleRollup:
    """Starts a scheduled schedule rollup in status requested."""
    return ScheduledScheduleRollup(
        code=code,
        label=label,
        schema_version=0,
        external_ref="",
        grace_days=0,
        window_days=0,
        sample_rate=0.0,
        country="",
        batch_size=0,
        threshold=0.0,
        row_count=0,
        status=ScheduledScheduleRollupStatus.REQUESTED,
    )


class ScheduledScheduleRollupRule(Protocol):
    """A rule a scheduled schedule rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledScheduleRollup) -> list[str]: ...


@dataclass
class ScheduledScheduleRollupCountryLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleRollup) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleRollupWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledScheduleRollup) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledScheduleRollupLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleRollupCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleRollupValidator:
    """Runs every rule of a scheduled schedule rollup."""

    rules: list[ScheduledScheduleRollupRule]

    def validate(self, item: ScheduledScheduleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledScheduleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledScheduleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_rollup_validator() -> ScheduledScheduleRollupValidator:
    return ScheduledScheduleRollupValidator(
        rules=[ScheduledScheduleRollupCountryLengthRule(max_length=16), ScheduledScheduleRollupWindowDaysRangeRule(min=32, max=64), ScheduledScheduleRollupLabelLengthRule(max_length=16), ScheduledScheduleRollupCodeLengthRule(max_length=255)],
    )


class ScheduledScheduleRollupStore(Protocol):
    """Keeps scheduled schedule rollups by code."""

    def find(self, code: str) -> ScheduledScheduleRollup | None: ...

    def save(self, item: ScheduledScheduleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledScheduleRollup]: ...


@dataclass
class MemoryScheduledScheduleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledScheduleRollup]
    order: list[str]

    def find(self, code: str) -> ScheduledScheduleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledScheduleRollup) -> None:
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

    def list(self) -> list[ScheduledScheduleRollup]:
        out: list[ScheduledScheduleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schedule_rollup_store() -> ScheduledScheduleRollupStore:
    return MemoryScheduledScheduleRollupStore(items={}, order=[])


@dataclass
class CachedScheduledScheduleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledScheduleRollupStore
    entries: dict[str, ScheduledScheduleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledScheduleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledScheduleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledScheduleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledScheduleRollup]:
        return self.inner.list()


def new_cached_scheduled_schedule_rollup_store(
    inner: MemoryScheduledScheduleRollupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledScheduleRollupStore:
    return CachedScheduledScheduleRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledScheduleRollupQuery:
    """Selects scheduled schedule rollups. Empty fields match all."""

    country: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledScheduleRollup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledScheduleRollup]) -> list[ScheduledScheduleRollup]:
        matched: list[ScheduledScheduleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schedule_rollups(
    store: ScheduledScheduleRollupStore,
    query: ScheduledScheduleRollupQuery,
) -> list[ScheduledScheduleRollup]:
    return query.apply(store.list())


@dataclass
class ScheduledScheduleRollupView:
    """How screens and exports show a scheduled schedule rollup."""

    code: str
    label: str
    schema_version_text: str
    external_ref_text: str
    grace_days_text: str
    window_days: str
    sample_rate: str
    country: str
    batch_size_text: str
    threshold: str
    row_count_text: str
    status_label: str


def to_scheduled_schedule_rollup_view(item: ScheduledScheduleRollup) -> ScheduledScheduleRollupView:
    return ScheduledScheduleRollupView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 120),
        schema_version_text=str(item.schema_version),
        external_ref_text=item.external_ref,
        grace_days_text=str(item.grace_days),
        window_days=str(item.window_days),
        sample_rate=format(item.sample_rate, ".2f"),
        country=item.country,
        batch_size_text=str(item.batch_size),
        threshold=format(item.threshold, ".2f"),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schedule_rollup_views(items: list[ScheduledScheduleRollup]) -> list[ScheduledScheduleRollupView]:
    views: list[ScheduledScheduleRollupView] = []
    for item in items:
        views.append(to_scheduled_schedule_rollup_view(item))
    return views


def sum_scheduled_schedule_rollup_view(view: ScheduledScheduleRollupView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_grace_days = int(view.grace_days_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_schema_version) + float(parsed_grace_days) + float(parsed_window_days)


@dataclass
class ScheduledScheduleRollupReport:
    """Totals of scheduled schedule rollups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_scheduled_schedule_rollup_report(
    title: str,
    items: list[ScheduledScheduleRollup],
    clock: Clock,
) -> ScheduledScheduleRollupReport:
    groups: dict[str, list[ScheduledScheduleRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledScheduleRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ScheduledScheduleRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_schedule_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_schedule_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_schedule_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
