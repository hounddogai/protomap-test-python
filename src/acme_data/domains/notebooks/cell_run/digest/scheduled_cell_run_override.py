"""Scheduled cell run overrides: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCellRunOverrideStatus(StrEnum):
    """Where a scheduled cell run override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledCellRunOverride:
    """A scheduled cell run override as the cell run team keeps it."""

    code: str
    name: str
    window_days: int
    expires_at: int
    revision: int
    segment: str
    category: str
    version: int
    drift: float
    status: ScheduledCellRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCellRunOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCellRunOverrideStatus) -> bool:
        match self.status:
            case ScheduledCellRunOverrideStatus.REQUESTED:
                match next_:
                    case ScheduledCellRunOverrideStatus.EXPIRED:
                        return True
                return False
            case ScheduledCellRunOverrideStatus.GRANTED:
                match next_:
                    case ScheduledCellRunOverrideStatus.EXPIRED:
                        return True
                return False
            case ScheduledCellRunOverrideStatus.REVOKED:
                return next_ == ScheduledCellRunOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledCellRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cell run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'scheduled cell run override'} {self.code}"

    def projected_value(self) -> float:
        return round(self.drift + float(self.expires_at), 2)

    def copy(self) -> ScheduledCellRunOverride:
        return ScheduledCellRunOverride(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            expires_at=self.expires_at,
            revision=self.revision,
            segment=self.segment,
            category=self.category,
            version=self.version,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_cell_run_override(code: str, name: str) -> ScheduledCellRunOverride:
    """Starts a scheduled cell run override in status requested."""
    return ScheduledCellRunOverride(
        code=code,
        name=name,
        window_days=0,
        expires_at=0,
        revision=0,
        segment="",
        category="",
        version=0,
        drift=0.0,
        status=ScheduledCellRunOverrideStatus.REQUESTED,
    )


class ScheduledCellRunOverrideRule(Protocol):
    """A rule a scheduled cell run override must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCellRunOverride) -> list[str]: ...


@dataclass
class ScheduledCellRunOverrideWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCellRunOverride) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledCellRunOverrideCategoryLengthRule:
    max_length: int

    def check(self, item: ScheduledCellRunOverride) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCellRunOverrideCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledCellRunOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledCellRunOverrideSegmentLengthRule:
    max_length: int

    def check(self, item: ScheduledCellRunOverride) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCellRunOverrideValidator:
    """Runs every rule of a scheduled cell run override."""

    rules: list[ScheduledCellRunOverrideRule]

    def validate(self, item: ScheduledCellRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCellRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCellRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cell_run_override_validator() -> ScheduledCellRunOverrideValidator:
    return ScheduledCellRunOverrideValidator(
        rules=[ScheduledCellRunOverrideWindowDaysRangeRule(min=16, max=16), ScheduledCellRunOverrideCategoryLengthRule(max_length=3600), ScheduledCellRunOverrideCodePrefixRule(prefix="REF"), ScheduledCellRunOverrideSegmentLengthRule(max_length=86400)],
    )


class ScheduledCellRunOverrideStore(Protocol):
    """Keeps scheduled cell run overrides by code."""

    def find(self, code: str) -> ScheduledCellRunOverride | None: ...

    def save(self, item: ScheduledCellRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCellRunOverride]: ...


@dataclass
class MemoryScheduledCellRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCellRunOverride]
    order: list[str]

    def find(self, code: str) -> ScheduledCellRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCellRunOverride) -> None:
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

    def list(self) -> list[ScheduledCellRunOverride]:
        out: list[ScheduledCellRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cell_run_override_store() -> ScheduledCellRunOverrideStore:
    return MemoryScheduledCellRunOverrideStore(items={}, order=[])


@dataclass
class CachedScheduledCellRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCellRunOverrideStore
    entries: dict[str, ScheduledCellRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCellRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCellRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCellRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCellRunOverride]:
        return self.inner.list()


def new_cached_scheduled_cell_run_override_store(
    inner: MemoryScheduledCellRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCellRunOverrideStore:
    return CachedScheduledCellRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCellRunOverrideQuery:
    """Selects scheduled cell run overrides. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCellRunOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCellRunOverride]) -> list[ScheduledCellRunOverride]:
        matched: list[ScheduledCellRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cell_run_overrides(
    store: ScheduledCellRunOverrideStore,
    query: ScheduledCellRunOverrideQuery,
) -> list[ScheduledCellRunOverride]:
    return query.apply(store.list())


@dataclass
class ScheduledCellRunOverrideView:
    """How screens and exports show a scheduled cell run override."""

    code: str
    name_text: str
    window_days: str
    expires_at_text: str
    revision_text: str
    segment: str
    category_text: str
    version: str
    drift: str
    status_label: str


def to_scheduled_cell_run_override_view(item: ScheduledCellRunOverride) -> ScheduledCellRunOverrideView:
    return ScheduledCellRunOverrideView(
        code=truncate(item.code, 40),
        name_text=item.name,
        window_days=str(item.window_days),
        expires_at_text=str(item.expires_at),
        revision_text=str(item.revision),
        segment=item.segment,
        category_text=item.category,
        version=str(item.version),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cell_run_override_views(
    items: list[ScheduledCellRunOverride],
) -> list[ScheduledCellRunOverrideView]:
    views: list[ScheduledCellRunOverrideView] = []
    for item in items:
        views.append(to_scheduled_cell_run_override_view(item))
    return views


def sum_scheduled_cell_run_override_view(view: ScheduledCellRunOverrideView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_expires_at = int(view.expires_at_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_window_days) + float(parsed_expires_at) + float(parsed_revision)


@dataclass
class ScheduledCellRunOverrideReport:
    """Totals of scheduled cell run overrides by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_cell_run_override_report(
    title: str,
    items: list[ScheduledCellRunOverride],
    clock: Clock,
) -> ScheduledCellRunOverrideReport:
    groups: dict[str, list[ScheduledCellRunOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCellRunOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ScheduledCellRunOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_cell_run_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cell-run-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_cell_run_override_code(code: str) -> str:
    """Puts a scheduled cell run override code in its canonical SCRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRO-"):
        return clean
    return f"SCRO-{clean.replace(' ', '-')}"


def scheduled_cell_run_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96924.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96924.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_cell_run_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
