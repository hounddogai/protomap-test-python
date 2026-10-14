"""Primary export preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryExportPreferenceStatus(StrEnum):
    """Where a primary export preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryExportPreference:
    """A primary export preference as the export team keeps it."""

    code: str
    label: str
    expires_at: int
    locale: str
    maximum: float
    segment: str
    status: PrimaryExportPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExportPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExportPreferenceStatus) -> bool:
        match self.status:
            case PrimaryExportPreferenceStatus.PLANNED:
                return next_ == PrimaryExportPreferenceStatus.IN_PROGRESS
            case PrimaryExportPreferenceStatus.SCHEDULED:
                return next_ == PrimaryExportPreferenceStatus.IN_PROGRESS or next_ == PrimaryExportPreferenceStatus.COMPLETED
            case PrimaryExportPreferenceStatus.IN_PROGRESS:
                match next_:
                    case PrimaryExportPreferenceStatus.COMPLETED | PrimaryExportPreferenceStatus.CANCELLED:
                        return True
                return False
            case PrimaryExportPreferenceStatus.COMPLETED:
                match next_:
                    case PrimaryExportPreferenceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExportPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary export preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(self.maximum - float(self.expires_at), 2)

    def copy(self) -> PrimaryExportPreference:
        return PrimaryExportPreference(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            locale=self.locale,
            maximum=self.maximum,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_export_preference(code: str, label: str) -> PrimaryExportPreference:
    """Starts a primary export preference in status planned."""
    return PrimaryExportPreference(
        code=code,
        label=label,
        expires_at=0,
        locale="",
        maximum=0.0,
        segment="",
        status=PrimaryExportPreferenceStatus.PLANNED,
    )


class PrimaryExportPreferenceRule(Protocol):
    """A rule a primary export preference must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExportPreference) -> list[str]: ...


@dataclass
class PrimaryExportPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryExportPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportPreferenceRequiredLocaleRule:
    message: str

    def check(self, item: PrimaryExportPreference) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExportPreferenceRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryExportPreference) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExportPreferenceLocaleLengthRule:
    max_length: int

    def check(self, item: PrimaryExportPreference) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportPreferenceRequiredLabelRule:
    message: str

    def check(self, item: PrimaryExportPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExportPreferenceValidator:
    """Runs every rule of a primary export preference."""

    rules: list[PrimaryExportPreferenceRule]

    def validate(self, item: PrimaryExportPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExportPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExportPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_export_preference_validator() -> PrimaryExportPreferenceValidator:
    return PrimaryExportPreferenceValidator(
        rules=[PrimaryExportPreferenceLabelLengthRule(max_length=86400), PrimaryExportPreferenceRequiredLocaleRule(message="primary export preference needs this field"), PrimaryExportPreferenceRequiredSegmentRule(message="primary export preference needs this field"), PrimaryExportPreferenceLocaleLengthRule(max_length=80), PrimaryExportPreferenceRequiredLabelRule(message="primary export preference needs a value")],
    )


class PrimaryExportPreferenceStore(Protocol):
    """Keeps primary export preferences by code."""

    def find(self, code: str) -> PrimaryExportPreference | None: ...

    def save(self, item: PrimaryExportPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExportPreference]: ...


@dataclass
class MemoryPrimaryExportPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExportPreference]
    order: list[str]

    def find(self, code: str) -> PrimaryExportPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExportPreference) -> None:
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

    def list(self) -> list[PrimaryExportPreference]:
        out: list[PrimaryExportPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_export_preference_store() -> PrimaryExportPreferenceStore:
    return MemoryPrimaryExportPreferenceStore(items={}, order=[])


@dataclass
class CachedPrimaryExportPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExportPreferenceStore
    entries: dict[str, PrimaryExportPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExportPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExportPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExportPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExportPreference]:
        return self.inner.list()


def new_cached_primary_export_preference_store(
    inner: MemoryPrimaryExportPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExportPreferenceStore:
    return CachedPrimaryExportPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExportPreferenceQuery:
    """Selects primary export preferences. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExportPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExportPreference]) -> list[PrimaryExportPreference]:
        matched: list[PrimaryExportPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_export_preferences(
    store: PrimaryExportPreferenceStore,
    query: PrimaryExportPreferenceQuery,
) -> list[PrimaryExportPreference]:
    return query.apply(store.list())


class PrimaryExportPreferenceStep(Protocol):
    """One step of the primary export preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExportPreference, value: float) -> float: ...


@dataclass
class TieredPrimaryExportPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryExportPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryExportPreferenceMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: PrimaryExportPreference, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentPrimaryExportPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryExportPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryExportPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExportPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryExportPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryExportPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocalePrimaryExportPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PrimaryExportPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryExportPreferenceEngine:
    """Runs the primary export preference steps in order and keeps a trace of each."""

    steps: list[PrimaryExportPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryExportPreference) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryExportPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_export_preference_engine() -> PrimaryExportPreferenceEngine:
    return PrimaryExportPreferenceEngine(
        steps=[TieredPrimaryExportPreferenceAdjuster(bounds=[28.0, 4093.0, 4419.0], rates=[1.0, 0.82, 1.01]), PrimaryExportPreferenceMaximumOffsetAdjuster(weight=1.41), PercentPrimaryExportPreferenceAdjuster(percent=16.7), MinimumPrimaryExportPreferenceAdjuster(minimum=27.7), RoundingPrimaryExportPreferenceAdjuster(step=0.1), LocalePrimaryExportPreferenceAdjuster(factors={"west": 1.31, "north": 0.83, "south": 0.81})],
        trace=[],
        floor=1.7,
        ceiling=64669.6,
    )


@dataclass
class PrimaryExportPreferenceView:
    """How screens and exports show a primary export preference."""

    code: str
    label: str
    expires_at_text: str
    locale_text: str
    maximum: str
    segment: str
    status_label: str


def to_primary_export_preference_view(item: PrimaryExportPreference) -> PrimaryExportPreferenceView:
    return PrimaryExportPreferenceView(
        code=truncate(item.code, 120),
        label=item.label,
        expires_at_text=str(item.expires_at),
        locale_text=item.locale,
        maximum=format(item.maximum, ".2f"),
        segment=truncate(item.segment, 40),
        status_label=f"{item.status}".upper(),
    )


def to_primary_export_preference_views(items: list[PrimaryExportPreference]) -> list[PrimaryExportPreferenceView]:
    views: list[PrimaryExportPreferenceView] = []
    for item in items:
        views.append(to_primary_export_preference_view(item))
    return views


def sum_primary_export_preference_view(view: PrimaryExportPreferenceView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_expires_at) + parsed_maximum


@dataclass
class PrimaryExportPreferenceReport:
    """Totals of primary export preferences by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_primary_export_preference_report(
    title: str,
    items: list[PrimaryExportPreference],
    clock: Clock,
) -> PrimaryExportPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryExportPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryExportPreferenceCoordinator:
    """Moves primary export preferences through their life cycle and keeps a journal of what it did."""

    store: PrimaryExportPreferenceStore
    validator: PrimaryExportPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryExportPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary export preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryExportPreferenceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary export preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryExportPreferenceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary export preference {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_export_preference_coordinator(
    store: PrimaryExportPreferenceStore,
    clock: Clock,
) -> PrimaryExportPreferenceCoordinator:
    return PrimaryExportPreferenceCoordinator(
        store=store,
        validator=default_primary_export_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_export_preference_engine(),
    )


def primary_export_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_primary_export_preference_code(code: str) -> str:
    """Puts a primary export preference code in its canonical PEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEP-"):
        return clean
    return f"PEP-{clean.replace(' ', '-')}"


def classify_primary_export_preference(score: float) -> str:
    """Names the band a primary export preference score falls in."""
    if score < 13.2:
        return "minimal"
    if score < 28.6:
        return "critical"
    if score < 45.3:
        return "medium"
    if score < 97.2:
        return "ok"
    return "high"
