"""Measure baselines: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.view_threshold.lenient_view_summary import LenientViewSummary
from acme_data.domains.semantic.view.view_threshold.tiered_view_threshold import (
    normalize_tiered_view_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureBaselineStatus(StrEnum):
    """Where a measure baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureBaseline:
    """One measure baseline, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    title: str
    column: str
    priority: int
    owner_id: str
    freshness_hours: int
    status: MeasureBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureBaselineStatus) -> bool:
        match self.status:
            case MeasureBaselineStatus.DRAFT:
                return next_ == MeasureBaselineStatus.PENDING
            case MeasureBaselineStatus.PENDING:
                match next_:
                    case MeasureBaselineStatus.ACTIVE | MeasureBaselineStatus.CLOSED:
                        return True
                return False
            case MeasureBaselineStatus.ACTIVE:
                match next_:
                    case MeasureBaselineStatus.CLOSED:
                        return True
                return False
            case MeasureBaselineStatus.SUSPENDED:
                return next_ == MeasureBaselineStatus.CLOSED
        return False

    def move_to(self, next_: MeasureBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'measure baseline'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.freshness_hours) - float(self.retries), 2)

    def copy(self) -> MeasureBaseline:
        return MeasureBaseline(
            code=self.code,
            name=self.name,
            retries=self.retries,
            title=self.title,
            column=self.column,
            priority=self.priority,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_baseline(code: str, name: str) -> MeasureBaseline:
    """Starts a measure baseline in status draft."""
    return MeasureBaseline(
        code=code,
        name=name,
        retries=0,
        title="",
        column="",
        priority=0,
        owner_id="",
        freshness_hours=0,
        status=MeasureBaselineStatus.DRAFT,
    )


class MeasureBaselineRule(Protocol):
    """A rule a measure baseline must pass. Check returns its problems, or none."""

    def check(self, item: MeasureBaseline) -> list[str]: ...


@dataclass
class MeasureBaselineRequiredNameRule:
    message: str

    def check(self, item: MeasureBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureBaselineRetriesRangeRule:
    min: int
    max: int

    def check(self, item: MeasureBaseline) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureBaselineColumnLengthRule:
    max_length: int

    def check(self, item: MeasureBaseline) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureBaselineCodeLengthRule:
    max_length: int

    def check(self, item: MeasureBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureBaselinePriorityRangeRule:
    min: int
    max: int

    def check(self, item: MeasureBaseline) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class MeasureBaselineCodePrefixRule:
    prefix: str

    def check(self, item: MeasureBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureBaselineValidator:
    """Runs every rule of a measure baseline."""

    rules: list[MeasureBaselineRule]

    def validate(self, item: MeasureBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_baseline_validator() -> MeasureBaselineValidator:
    return MeasureBaselineValidator(
        rules=[MeasureBaselineRequiredNameRule(message="measure baseline needs this field"), MeasureBaselineRetriesRangeRule(min=16, max=1000), MeasureBaselineColumnLengthRule(max_length=120), MeasureBaselineCodeLengthRule(max_length=255), MeasureBaselinePriorityRangeRule(min=32, max=86400), MeasureBaselineCodePrefixRule(prefix="REF")],
    )


class MeasureBaselineStore(Protocol):
    """Keeps measure baselines by code."""

    def find(self, code: str) -> MeasureBaseline | None: ...

    def save(self, item: MeasureBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureBaseline]: ...


@dataclass
class MemoryMeasureBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureBaseline]
    order: list[str]

    def find(self, code: str) -> MeasureBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureBaseline) -> None:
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

    def list(self) -> list[MeasureBaseline]:
        out: list[MeasureBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_baseline_store() -> MeasureBaselineStore:
    return MemoryMeasureBaselineStore(items={}, order=[])


@dataclass
class CachedMeasureBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureBaselineStore
    entries: dict[str, MeasureBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureBaseline]:
        return self.inner.list()


def new_cached_measure_baseline_store(
    inner: MemoryMeasureBaselineStore,
    ttl: int,
    clock: Clock,
) -> MeasureBaselineStore:
    return CachedMeasureBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureBaselineQuery:
    """Selects measure baselines. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureBaseline]) -> list[MeasureBaseline]:
        matched: list[MeasureBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_baselines(store: MeasureBaselineStore, query: MeasureBaselineQuery) -> list[MeasureBaseline]:
    return query.apply(store.list())


@dataclass
class MeasureBaselineView:
    """How screens and exports show a measure baseline."""

    code: str
    name: str
    retries: str
    title: str
    column: str
    priority: str
    owner_id: str
    freshness_hours_text: str
    status_label: str


def to_measure_baseline_view(item: MeasureBaseline) -> MeasureBaselineView:
    return MeasureBaselineView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        retries=str(item.retries),
        title=item.title,
        column=truncate(item.column, 64),
        priority=str(item.priority),
        owner_id=truncate(item.owner_id, 80),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_measure_baseline_views(items: list[MeasureBaseline]) -> list[MeasureBaselineView]:
    views: list[MeasureBaselineView] = []
    for item in items:
        views.append(to_measure_baseline_view(item))
    return views


def sum_measure_baseline_view(view: MeasureBaselineView) -> float:
    parsed_retries = int(view.retries)
    parsed_priority = int(view.priority)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_retries) + float(parsed_priority) + float(parsed_freshness_hours)


@dataclass
class MeasureBaselineReport:
    """Totals of measure baselines by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_measure_baseline_report(title: str, items: list[MeasureBaseline], clock: Clock) -> MeasureBaselineReport:
    groups: dict[str, list[MeasureBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MeasureBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return MeasureBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_measure_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def measure_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_lenient_view_summaries_for_baseline(items: list[LenientViewSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_measure_baselines_from_summary(items: list[LenientViewSummary]) -> list[MeasureBaseline]:
    out: list[MeasureBaseline] = []
    for item in items:
        derived = new_measure_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_measure_baseline(item: MeasureBaseline) -> str:
    return normalize_tiered_view_threshold_code(item.code)
