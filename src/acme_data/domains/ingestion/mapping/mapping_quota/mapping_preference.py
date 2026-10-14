"""Mapping preferences: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.record_item.default_backfill_record import DefaultBackfillRecord
from acme_data.domains.ingestion.backfill.record_item.manual_backfill_agreement import (
    normalize_manual_backfill_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingPreferenceStatus(StrEnum):
    """Where a mapping preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MappingPreference:
    """A mapping preference as the mapping team keeps it."""

    code: str
    title: str
    watermark: int
    checksum: str
    retries: int
    floor_value: float
    visible: bool
    margin: float
    minimum: float
    job_id: str
    duration_minutes: int
    status: MappingPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MappingPreferenceStatus) -> bool:
        match self.status:
            case MappingPreferenceStatus.PLANNED:
                return next_ == MappingPreferenceStatus.SCHEDULED
            case MappingPreferenceStatus.SCHEDULED:
                return next_ == MappingPreferenceStatus.IN_PROGRESS or next_ == MappingPreferenceStatus.CANCELLED
            case MappingPreferenceStatus.IN_PROGRESS:
                return next_ == MappingPreferenceStatus.CANCELLED
            case MappingPreferenceStatus.COMPLETED:
                match next_:
                    case MappingPreferenceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.margin - float(self.duration_minutes), 2)

    def copy(self) -> MappingPreference:
        return MappingPreference(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            checksum=self.checksum,
            retries=self.retries,
            floor_value=self.floor_value,
            visible=self.visible,
            margin=self.margin,
            minimum=self.minimum,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_mapping_preference(code: str, title: str) -> MappingPreference:
    """Starts a mapping preference in status planned."""
    return MappingPreference(
        code=code,
        title=title,
        watermark=0,
        checksum="",
        retries=0,
        floor_value=0.0,
        visible=False,
        margin=0.0,
        minimum=0.0,
        job_id="",
        duration_minutes=0,
        status=MappingPreferenceStatus.PLANNED,
    )


class MappingPreferenceRule(Protocol):
    """A rule a mapping preference must pass. Check returns its problems, or none."""

    def check(self, item: MappingPreference) -> list[str]: ...


@dataclass
class MappingPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: MappingPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingPreferenceRequiredJobIdRule:
    message: str

    def check(self, item: MappingPreference) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingPreferenceRetriesRangeRule:
    min: int
    max: int

    def check(self, item: MappingPreference) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class MappingPreferenceValidator:
    """Runs every rule of a mapping preference."""

    rules: list[MappingPreferenceRule]

    def validate(self, item: MappingPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_preference_validator() -> MappingPreferenceValidator:
    return MappingPreferenceValidator(
        rules=[MappingPreferenceCodeLengthRule(max_length=3600), MappingPreferenceRequiredJobIdRule(message="mapping preference needs an entry"), MappingPreferenceRetriesRangeRule(min=120, max=3600)],
    )


class MappingPreferenceStore(Protocol):
    """Keeps mapping preferences by code."""

    def find(self, code: str) -> MappingPreference | None: ...

    def save(self, item: MappingPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingPreference]: ...


@dataclass
class MemoryMappingPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingPreference]
    order: list[str]

    def find(self, code: str) -> MappingPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingPreference) -> None:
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

    def list(self) -> list[MappingPreference]:
        out: list[MappingPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_preference_store() -> MappingPreferenceStore:
    return MemoryMappingPreferenceStore(items={}, order=[])


@dataclass
class CachedMappingPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingPreferenceStore
    entries: dict[str, MappingPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingPreference]:
        return self.inner.list()


def new_cached_mapping_preference_store(
    inner: MemoryMappingPreferenceStore,
    ttl: int,
    clock: Clock,
) -> MappingPreferenceStore:
    return CachedMappingPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingPreferenceQuery:
    """Selects mapping preferences. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingPreference]) -> list[MappingPreference]:
        matched: list[MappingPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_preferences(
    store: MappingPreferenceStore,
    query: MappingPreferenceQuery,
) -> list[MappingPreference]:
    return query.apply(store.list())


class MappingPreferenceFactor(Protocol):
    """One step of the mapping preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingPreference, value: float) -> float: ...


@dataclass
class PercentMappingPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleMappingPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MappingPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMappingPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumMappingPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MappingPreferenceMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: MappingPreference, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MappingPreferenceEngine:
    """Runs the mapping preference steps in order and keeps a trace of each."""

    steps: list[MappingPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MappingPreference) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[MappingPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_mapping_preference_engine() -> MappingPreferenceEngine:
    return MappingPreferenceEngine(
        steps=[PercentMappingPreferenceAdjuster(percent=-1.5), TitleMappingPreferenceAdjuster(factors={"south": 1.37}), CapMappingPreferenceAdjuster(cap=42651.0), MinimumMappingPreferenceAdjuster(minimum=30.8), MappingPreferenceMinimumOffsetAdjuster(weight=1.13)],
        trace=[],
        floor=0.1,
        ceiling=25999.0,
    )


@dataclass
class MappingPreferenceView:
    """How screens and exports show a mapping preference."""

    code_text: str
    title_text: str
    watermark: str
    checksum: str
    retries: str
    floor_value: str
    visible: str
    margin_text: str
    minimum: str
    job_id_text: str
    duration_minutes: str
    status_label: str


def to_mapping_preference_view(item: MappingPreference) -> MappingPreferenceView:
    return MappingPreferenceView(
        code_text=item.code,
        title_text=item.title,
        watermark=str(item.watermark),
        checksum=truncate(item.checksum, 120),
        retries=str(item.retries),
        floor_value=format(item.floor_value, ".2f"),
        visible=f"{item.visible}",
        margin_text=format(item.margin, ".2f"),
        minimum=format(item.minimum, ".2f"),
        job_id_text=truncate(item.job_id, 80),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_preference_views(items: list[MappingPreference]) -> list[MappingPreferenceView]:
    views: list[MappingPreferenceView] = []
    for item in items:
        views.append(to_mapping_preference_view(item))
    return views


def sum_mapping_preference_view(view: MappingPreferenceView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_retries = int(view.retries)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_watermark) + float(parsed_retries) + parsed_floor_value


@dataclass
class MappingPreferenceReport:
    """Totals of mapping preferences by title."""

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


def build_mapping_preference_report(
    title: str,
    items: list[MappingPreference],
    clock: Clock,
) -> MappingPreferenceReport:
    groups: dict[str, list[MappingPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return MappingPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def mapping_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_mapping_preference_code(code: str) -> str:
    """Puts a mapping preference code in its canonical MP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MP-"):
        return clean
    return f"MP-{clean.replace(' ', '-')}"


def summarize_default_backfill_records_for_preference(items: list[DefaultBackfillRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_mapping_preferences_from_record(items: list[DefaultBackfillRecord]) -> list[MappingPreference]:
    out: list[MappingPreference] = []
    for item in items:
        derived = new_mapping_preference(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_mapping_preference(item: MappingPreference) -> str:
    return normalize_manual_backfill_agreement_code(item.code)
