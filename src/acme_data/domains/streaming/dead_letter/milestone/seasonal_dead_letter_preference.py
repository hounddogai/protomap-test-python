"""Seasonal dead letter preferences: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalDeadLetterPreferenceStatus(StrEnum):
    """Where a seasonal dead letter preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalDeadLetterPreference:
    """A seasonal dead letter preference. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    country: str
    score: float
    minimum: float
    phone: str
    unit: str
    revision: int
    tags: list[str]
    status: SeasonalDeadLetterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDeadLetterPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDeadLetterPreferenceStatus) -> bool:
        match self.status:
            case SeasonalDeadLetterPreferenceStatus.OPEN:
                return next_ == SeasonalDeadLetterPreferenceStatus.REOPENED or next_ == SeasonalDeadLetterPreferenceStatus.ARCHIVED
            case SeasonalDeadLetterPreferenceStatus.IN_REVIEW:
                return next_ == SeasonalDeadLetterPreferenceStatus.REOPENED or next_ == SeasonalDeadLetterPreferenceStatus.ARCHIVED
            case SeasonalDeadLetterPreferenceStatus.RESOLVED:
                match next_:
                    case SeasonalDeadLetterPreferenceStatus.REOPENED:
                        return True
                return False
            case SeasonalDeadLetterPreferenceStatus.REOPENED:
                match next_:
                    case SeasonalDeadLetterPreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDeadLetterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dead letter preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.minimum + float(self.bytes_scanned), 2)

    def copy(self) -> SeasonalDeadLetterPreference:
        return SeasonalDeadLetterPreference(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            country=self.country,
            score=self.score,
            minimum=self.minimum,
            phone=self.phone,
            unit=self.unit,
            revision=self.revision,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_dead_letter_preference(code: str, label: str) -> SeasonalDeadLetterPreference:
    """Starts a seasonal dead letter preference in status open."""
    return SeasonalDeadLetterPreference(
        code=code,
        label=label,
        bytes_scanned=0,
        country="",
        score=0.0,
        minimum=0.0,
        phone="",
        unit="",
        revision=0,
        tags=[],
        status=SeasonalDeadLetterPreferenceStatus.OPEN,
    )


class SeasonalDeadLetterPreferenceRule(Protocol):
    """A rule a seasonal dead letter preference must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDeadLetterPreference) -> list[str]: ...


@dataclass
class SeasonalDeadLetterPreferenceRequiredCodeRule:
    message: str

    def check(self, item: SeasonalDeadLetterPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDeadLetterPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDeadLetterPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDeadLetterPreferenceAllowedCountryRule:
    allowed: list[str]

    def check(self, item: SeasonalDeadLetterPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is above maximum"]
        return []


@dataclass
class SeasonalDeadLetterPreferenceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDeadLetterPreference) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDeadLetterPreferenceValidator:
    """Runs every rule of a seasonal dead letter preference."""

    rules: list[SeasonalDeadLetterPreferenceRule]

    def validate(self, item: SeasonalDeadLetterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalDeadLetterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDeadLetterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dead_letter_preference_validator() -> SeasonalDeadLetterPreferenceValidator:
    return SeasonalDeadLetterPreferenceValidator(
        rules=[SeasonalDeadLetterPreferenceRequiredCodeRule(message="seasonal dead letter preference needs a value"), SeasonalDeadLetterPreferenceCodePrefixRule(prefix="Q"), SeasonalDeadLetterPreferenceAllowedCountryRule(allowed=[]), SeasonalDeadLetterPreferenceMinimumRangeRule(min=7.6, max=2517.8)],
    )


class SeasonalDeadLetterPreferenceStore(Protocol):
    """Keeps seasonal dead letter preferences by code."""

    def find(self, code: str) -> SeasonalDeadLetterPreference | None: ...

    def save(self, item: SeasonalDeadLetterPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDeadLetterPreference]: ...


@dataclass
class MemorySeasonalDeadLetterPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDeadLetterPreference]
    order: list[str]

    def find(self, code: str) -> SeasonalDeadLetterPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDeadLetterPreference) -> None:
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

    def list(self) -> list[SeasonalDeadLetterPreference]:
        out: list[SeasonalDeadLetterPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dead_letter_preference_store() -> SeasonalDeadLetterPreferenceStore:
    return MemorySeasonalDeadLetterPreferenceStore(items={}, order=[])


@dataclass
class CachedSeasonalDeadLetterPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDeadLetterPreferenceStore
    entries: dict[str, SeasonalDeadLetterPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDeadLetterPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDeadLetterPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDeadLetterPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDeadLetterPreference]:
        return self.inner.list()


def new_cached_seasonal_dead_letter_preference_store(
    inner: MemorySeasonalDeadLetterPreferenceStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDeadLetterPreferenceStore:
    return CachedSeasonalDeadLetterPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDeadLetterPreferenceQuery:
    """Selects seasonal dead letter preferences. Empty fields match all."""

    country: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDeadLetterPreference) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDeadLetterPreference]) -> list[SeasonalDeadLetterPreference]:
        matched: list[SeasonalDeadLetterPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dead_letter_preferences(
    store: SeasonalDeadLetterPreferenceStore,
    query: SeasonalDeadLetterPreferenceQuery,
) -> list[SeasonalDeadLetterPreference]:
    return query.apply(store.list())


@dataclass
class SeasonalDeadLetterPreferenceView:
    """How screens and exports show a seasonal dead letter preference."""

    code: str
    label_text: str
    bytes_scanned_text: str
    country_text: str
    score: str
    minimum: str
    phone: str
    unit: str
    revision: str
    status_label: str


def to_seasonal_dead_letter_preference_view(item: SeasonalDeadLetterPreference) -> SeasonalDeadLetterPreferenceView:
    return SeasonalDeadLetterPreferenceView(
        code=item.code,
        label_text=item.label,
        bytes_scanned_text=str(item.bytes_scanned),
        country_text=item.country,
        score=format(item.score, ".2f"),
        minimum=format(item.minimum, ".2f"),
        phone=truncate(item.phone, 120),
        unit=item.unit,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_dead_letter_preference_views(
    items: list[SeasonalDeadLetterPreference],
) -> list[SeasonalDeadLetterPreferenceView]:
    views: list[SeasonalDeadLetterPreferenceView] = []
    for item in items:
        views.append(to_seasonal_dead_letter_preference_view(item))
    return views


def sum_seasonal_dead_letter_preference_view(view: SeasonalDeadLetterPreferenceView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_score = float(view.score)
    parsed_minimum = float(view.minimum)
    return float(parsed_bytes_scanned) + parsed_score + parsed_minimum


@dataclass
class SeasonalDeadLetterPreferenceReport:
    """Totals of seasonal dead letter preferences by country."""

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


def build_seasonal_dead_letter_preference_report(
    title: str,
    items: list[SeasonalDeadLetterPreference],
    clock: Clock,
) -> SeasonalDeadLetterPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalDeadLetterPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalDeadLetterPreferenceDesk:
    """Moves seasonal dead letter preferences through their life cycle and keeps a journal of what it did."""

    store: SeasonalDeadLetterPreferenceStore
    validator: SeasonalDeadLetterPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dead letter preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalDeadLetterPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dead letter preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalDeadLetterPreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_seasonal_dead_letter_preference_desk(
    store: SeasonalDeadLetterPreferenceStore,
    clock: Clock,
) -> SeasonalDeadLetterPreferenceDesk:
    return SeasonalDeadLetterPreferenceDesk(
        store=store,
        validator=default_seasonal_dead_letter_preference_validator(),
        clock=clock,
        journal=[],
    )


def merge_seasonal_dead_letter_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_dead_letter_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
