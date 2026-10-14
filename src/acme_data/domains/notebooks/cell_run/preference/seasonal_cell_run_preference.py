"""Seasonal cell run preferences: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.adjustment.cell_run_record import CellRunRecord, classify_cell_run_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalCellRunPreferenceStatus(StrEnum):
    """Where a seasonal cell run preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalCellRunPreference:
    """A seasonal cell run preference as the cell run team keeps it."""

    code: str
    label: str
    timezone: str
    channel: str
    pinned: bool
    source: str
    created_at: int
    weight: float
    status: SeasonalCellRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCellRunPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCellRunPreferenceStatus) -> bool:
        match self.status:
            case SeasonalCellRunPreferenceStatus.OPEN:
                match next_:
                    case SeasonalCellRunPreferenceStatus.ARCHIVED:
                        return True
                return False
            case SeasonalCellRunPreferenceStatus.IN_REVIEW:
                match next_:
                    case SeasonalCellRunPreferenceStatus.RESOLVED:
                        return True
                return False
            case SeasonalCellRunPreferenceStatus.RESOLVED:
                match next_:
                    case SeasonalCellRunPreferenceStatus.ARCHIVED:
                        return True
                return False
            case SeasonalCellRunPreferenceStatus.REOPENED:
                match next_:
                    case SeasonalCellRunPreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCellRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cell run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(self.weight * float(self.created_at), 2)

    def copy(self) -> SeasonalCellRunPreference:
        return SeasonalCellRunPreference(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            channel=self.channel,
            pinned=self.pinned,
            source=self.source,
            created_at=self.created_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_cell_run_preference(code: str, label: str) -> SeasonalCellRunPreference:
    """Starts a seasonal cell run preference in status open."""
    return SeasonalCellRunPreference(
        code=code,
        label=label,
        timezone="",
        channel="",
        pinned=False,
        source="",
        created_at=0,
        weight=0.0,
        status=SeasonalCellRunPreferenceStatus.OPEN,
    )


class SeasonalCellRunPreferenceRule(Protocol):
    """A rule a seasonal cell run preference must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCellRunPreference) -> list[str]: ...


@dataclass
class SeasonalCellRunPreferenceWeightRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalCellRunPreference) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class SeasonalCellRunPreferenceChannelLengthRule:
    max_length: int

    def check(self, item: SeasonalCellRunPreference) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCellRunPreferenceRequiredChannelRule:
    message: str

    def check(self, item: SeasonalCellRunPreference) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCellRunPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalCellRunPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCellRunPreferenceTimezoneLengthRule:
    max_length: int

    def check(self, item: SeasonalCellRunPreference) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCellRunPreferenceRequiredLabelRule:
    message: str

    def check(self, item: SeasonalCellRunPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCellRunPreferenceValidator:
    """Runs every rule of a seasonal cell run preference."""

    rules: list[SeasonalCellRunPreferenceRule]

    def validate(self, item: SeasonalCellRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalCellRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCellRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cell_run_preference_validator() -> SeasonalCellRunPreferenceValidator:
    return SeasonalCellRunPreferenceValidator(
        rules=[SeasonalCellRunPreferenceWeightRangeRule(min=0.5, max=4648.8), SeasonalCellRunPreferenceChannelLengthRule(max_length=86400), SeasonalCellRunPreferenceRequiredChannelRule(message="seasonal cell run preference needs an entry"), SeasonalCellRunPreferenceLabelLengthRule(max_length=3600), SeasonalCellRunPreferenceTimezoneLengthRule(max_length=64), SeasonalCellRunPreferenceRequiredLabelRule(message="seasonal cell run preference needs an entry")],
    )


class SeasonalCellRunPreferenceStore(Protocol):
    """Keeps seasonal cell run preferences by code."""

    def find(self, code: str) -> SeasonalCellRunPreference | None: ...

    def save(self, item: SeasonalCellRunPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCellRunPreference]: ...


@dataclass
class MemorySeasonalCellRunPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCellRunPreference]
    order: list[str]

    def find(self, code: str) -> SeasonalCellRunPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCellRunPreference) -> None:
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

    def list(self) -> list[SeasonalCellRunPreference]:
        out: list[SeasonalCellRunPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cell_run_preference_store() -> SeasonalCellRunPreferenceStore:
    return MemorySeasonalCellRunPreferenceStore(items={}, order=[])


@dataclass
class CachedSeasonalCellRunPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCellRunPreferenceStore
    entries: dict[str, SeasonalCellRunPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCellRunPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCellRunPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCellRunPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCellRunPreference]:
        return self.inner.list()


def new_cached_seasonal_cell_run_preference_store(
    inner: MemorySeasonalCellRunPreferenceStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCellRunPreferenceStore:
    return CachedSeasonalCellRunPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCellRunPreferenceQuery:
    """Selects seasonal cell run preferences. Empty fields match all."""

    channel: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCellRunPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCellRunPreference]) -> list[SeasonalCellRunPreference]:
        matched: list[SeasonalCellRunPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cell_run_preferences(
    store: SeasonalCellRunPreferenceStore,
    query: SeasonalCellRunPreferenceQuery,
) -> list[SeasonalCellRunPreference]:
    return query.apply(store.list())


class SeasonalCellRunPreferenceModifier(Protocol):
    """One step of the seasonal cell run preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCellRunPreference, value: float) -> float: ...


@dataclass
class FlaggedSeasonalCellRunPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalCellRunPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalCellRunPreferenceWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: SeasonalCellRunPreference, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentSeasonalCellRunPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalCellRunPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalCellRunPreferenceEngine:
    """Runs the seasonal cell run preference steps in order and keeps a trace of each."""

    steps: list[SeasonalCellRunPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalCellRunPreference) -> float:
        current = item.projected_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalCellRunPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_cell_run_preference_engine(flags: Registry) -> SeasonalCellRunPreferenceEngine:
    return SeasonalCellRunPreferenceEngine(
        steps=[FlaggedSeasonalCellRunPreferenceAdjuster(flags=flags, flag="seasonal-cell-run-preference-primary", percent=5.5), SeasonalCellRunPreferenceWeightOffsetAdjuster(weight=0.76), PercentSeasonalCellRunPreferenceAdjuster(percent=6.4)],
        trace=[],
        floor=1.3,
        ceiling=9370.0,
    )


@dataclass
class SeasonalCellRunPreferenceView:
    """How screens and exports show a seasonal cell run preference."""

    code: str
    label: str
    timezone_text: str
    channel: str
    pinned: str
    source: str
    created_at: str
    weight: str
    status_label: str


def to_seasonal_cell_run_preference_view(item: SeasonalCellRunPreference) -> SeasonalCellRunPreferenceView:
    return SeasonalCellRunPreferenceView(
        code=item.code,
        label=item.label,
        timezone_text=item.timezone,
        channel=truncate(item.channel, 120),
        pinned=f"{item.pinned}",
        source=item.source,
        created_at=str(item.created_at),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cell_run_preference_views(
    items: list[SeasonalCellRunPreference],
) -> list[SeasonalCellRunPreferenceView]:
    views: list[SeasonalCellRunPreferenceView] = []
    for item in items:
        views.append(to_seasonal_cell_run_preference_view(item))
    return views


def sum_seasonal_cell_run_preference_view(view: SeasonalCellRunPreferenceView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_weight = float(view.weight)
    return float(parsed_created_at) + parsed_weight


@dataclass
class SeasonalCellRunPreferenceReport:
    """Totals of seasonal cell run preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_seasonal_cell_run_preference_report(
    title: str,
    items: list[SeasonalCellRunPreference],
    clock: Clock,
) -> SeasonalCellRunPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalCellRunPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_cell_run_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_cell_run_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82679.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82679.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_cell_run_records_for_preference(items: list[CellRunRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_seasonal_cell_run_preferences_from_record(items: list[CellRunRecord]) -> list[SeasonalCellRunPreference]:
    out: list[SeasonalCellRunPreference] = []
    for item in items:
        derived = new_seasonal_cell_run_preference(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_seasonal_cell_run_preference(item: SeasonalCellRunPreference) -> str:
    return classify_cell_run_record(item.projected_value())
