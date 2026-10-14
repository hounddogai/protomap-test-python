"""Seasonal export windows: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.variance.manual_export_variance import (
    ManualExportVariance,
    manual_export_variance_bucket,
)
from acme_data.domains.notebooks.parameter.mapping.parameter_mapping import (
    ParameterMapping,
    classify_parameter_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExportWindowStatus(StrEnum):
    """Where a seasonal export window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalExportWindow:
    """A seasonal export window. Its code is unique within a tenant."""

    code: str
    label: str
    timezone: str
    title: str
    phone: str
    amount: float
    status: SeasonalExportWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExportWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExportWindowStatus) -> bool:
        match self.status:
            case SeasonalExportWindowStatus.OPEN:
                match next_:
                    case SeasonalExportWindowStatus.REOPENED | SeasonalExportWindowStatus.ARCHIVED:
                        return True
                return False
            case SeasonalExportWindowStatus.IN_REVIEW:
                match next_:
                    case SeasonalExportWindowStatus.ARCHIVED:
                        return True
                return False
            case SeasonalExportWindowStatus.RESOLVED:
                return next_ == SeasonalExportWindowStatus.REOPENED or next_ == SeasonalExportWindowStatus.ARCHIVED
            case SeasonalExportWindowStatus.REOPENED:
                return next_ == SeasonalExportWindowStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalExportWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal export window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> SeasonalExportWindow:
        return SeasonalExportWindow(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            title=self.title,
            phone=self.phone,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_export_window(code: str, label: str) -> SeasonalExportWindow:
    """Starts a seasonal export window in status open."""
    return SeasonalExportWindow(
        code=code,
        label=label,
        timezone="",
        title="",
        phone="",
        amount=0.0,
        status=SeasonalExportWindowStatus.OPEN,
    )


class SeasonalExportWindowRule(Protocol):
    """A rule a seasonal export window must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExportWindow) -> list[str]: ...


@dataclass
class SeasonalExportWindowCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalExportWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalExportWindowLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalExportWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportWindowTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalExportWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportWindowRequiredTitleRule:
    message: str

    def check(self, item: SeasonalExportWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportWindowCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExportWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportWindowValidator:
    """Runs every rule of a seasonal export window."""

    rules: list[SeasonalExportWindowRule]

    def validate(self, item: SeasonalExportWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExportWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExportWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_export_window_validator() -> SeasonalExportWindowValidator:
    return SeasonalExportWindowValidator(
        rules=[SeasonalExportWindowCodePrefixRule(prefix="REF"), SeasonalExportWindowLabelLengthRule(max_length=1000), SeasonalExportWindowTitleLengthRule(max_length=64), SeasonalExportWindowRequiredTitleRule(message="seasonal export window needs a value"), SeasonalExportWindowCodeLengthRule(max_length=255)],
    )


class SeasonalExportWindowStore(Protocol):
    """Keeps seasonal export windows by code."""

    def find(self, code: str) -> SeasonalExportWindow | None: ...

    def save(self, item: SeasonalExportWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExportWindow]: ...


@dataclass
class MemorySeasonalExportWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExportWindow]
    order: list[str]

    def find(self, code: str) -> SeasonalExportWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExportWindow) -> None:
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

    def list(self) -> list[SeasonalExportWindow]:
        out: list[SeasonalExportWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_export_window_store() -> SeasonalExportWindowStore:
    return MemorySeasonalExportWindowStore(items={}, order=[])


@dataclass
class CachedSeasonalExportWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExportWindowStore
    entries: dict[str, SeasonalExportWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExportWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExportWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExportWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExportWindow]:
        return self.inner.list()


def new_cached_seasonal_export_window_store(
    inner: MemorySeasonalExportWindowStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExportWindowStore:
    return CachedSeasonalExportWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExportWindowQuery:
    """Selects seasonal export windows. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExportWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExportWindow]) -> list[SeasonalExportWindow]:
        matched: list[SeasonalExportWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_export_windows(
    store: SeasonalExportWindowStore,
    query: SeasonalExportWindowQuery,
) -> list[SeasonalExportWindow]:
    return query.apply(store.list())


@dataclass
class SeasonalExportWindowView:
    """How screens and exports show a seasonal export window."""

    code_text: str
    label: str
    timezone: str
    title: str
    phone: str
    amount_text: str
    status_label: str


def to_seasonal_export_window_view(item: SeasonalExportWindow) -> SeasonalExportWindowView:
    return SeasonalExportWindowView(
        code_text=item.code,
        label=item.label,
        timezone=item.timezone,
        title=item.title,
        phone=item.phone,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_export_window_views(items: list[SeasonalExportWindow]) -> list[SeasonalExportWindowView]:
    views: list[SeasonalExportWindowView] = []
    for item in items:
        views.append(to_seasonal_export_window_view(item))
    return views


def sum_seasonal_export_window_view(view: SeasonalExportWindowView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class SeasonalExportWindowReport:
    """Totals of seasonal export windows by label."""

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


def build_seasonal_export_window_report(
    title: str,
    items: list[SeasonalExportWindow],
    clock: Clock,
) -> SeasonalExportWindowReport:
    groups: dict[str, list[SeasonalExportWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExportWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalExportWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_export_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_export_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65266.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65266.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_export_variances_for_window(items: list[ManualExportVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_export_windows_from_variance(items: list[ManualExportVariance]) -> list[SeasonalExportWindow]:
    out: list[SeasonalExportWindow] = []
    for item in items:
        derived = new_seasonal_export_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_seasonal_export_window(item: SeasonalExportWindow) -> str:
    return manual_export_variance_bucket(item.measured_value())


def summarize_parameter_mappings_for_window(items: list[ParameterMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_seasonal_export_windows_from_mapping(items: list[ParameterMapping]) -> list[SeasonalExportWindow]:
    out: list[SeasonalExportWindow] = []
    for item in items:
        derived = new_seasonal_export_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_seasonal_export_window(item: SeasonalExportWindow) -> str:
    return classify_parameter_mapping(item.measured_value())
