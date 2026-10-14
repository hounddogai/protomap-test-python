"""Regional consent preferences: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalConsentPreferenceStatus(StrEnum):
    """Where a regional consent preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalConsentPreference:
    """A regional consent preference as the consent team keeps it."""

    code: str
    label: str
    summary: str
    contact_email: str
    partition: str
    schema_version: int
    locale: str
    updated_at: int
    duration_minutes: int
    row_count: int
    attributes: dict[str, str]
    status: RegionalConsentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentPreferenceStatus) -> bool:
        match self.status:
            case RegionalConsentPreferenceStatus.OPEN:
                return next_ == RegionalConsentPreferenceStatus.RESOLVED or next_ == RegionalConsentPreferenceStatus.ARCHIVED
            case RegionalConsentPreferenceStatus.IN_REVIEW:
                return next_ == RegionalConsentPreferenceStatus.ARCHIVED
            case RegionalConsentPreferenceStatus.RESOLVED:
                match next_:
                    case RegionalConsentPreferenceStatus.REOPENED:
                        return True
                return False
            case RegionalConsentPreferenceStatus.REOPENED:
                return next_ == RegionalConsentPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalConsentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.row_count) + float(self.schema_version), 2)

    def copy(self) -> RegionalConsentPreference:
        return RegionalConsentPreference(
            code=self.code,
            label=self.label,
            summary=self.summary,
            contact_email=self.contact_email,
            partition=self.partition,
            schema_version=self.schema_version,
            locale=self.locale,
            updated_at=self.updated_at,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_consent_preference(code: str, label: str) -> RegionalConsentPreference:
    """Starts a regional consent preference in status open."""
    return RegionalConsentPreference(
        code=code,
        label=label,
        summary="",
        contact_email="",
        partition="",
        schema_version=0,
        locale="",
        updated_at=0,
        duration_minutes=0,
        row_count=0,
        attributes={},
        status=RegionalConsentPreferenceStatus.OPEN,
    )


class RegionalConsentPreferenceRule(Protocol):
    """A rule a regional consent preference must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsentPreference) -> list[str]: ...


@dataclass
class RegionalConsentPreferenceContactEmailLengthRule:
    max_length: int

    def check(self, item: RegionalConsentPreference) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentPreferenceSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalConsentPreference) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class RegionalConsentPreferenceRequiredCodeRule:
    message: str

    def check(self, item: RegionalConsentPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentPreferenceValidator:
    """Runs every rule of a regional consent preference."""

    rules: list[RegionalConsentPreferenceRule]

    def validate(self, item: RegionalConsentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalConsentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consent_preference_validator() -> RegionalConsentPreferenceValidator:
    return RegionalConsentPreferenceValidator(
        rules=[RegionalConsentPreferenceContactEmailLengthRule(max_length=3600), RegionalConsentPreferenceSchemaVersionRangeRule(min=64, max=64), RegionalConsentPreferenceRequiredCodeRule(message="regional consent preference needs a value")],
    )


class RegionalConsentPreferenceStore(Protocol):
    """Keeps regional consent preferences by code."""

    def find(self, code: str) -> RegionalConsentPreference | None: ...

    def save(self, item: RegionalConsentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsentPreference]: ...


@dataclass
class MemoryRegionalConsentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsentPreference]
    order: list[str]

    def find(self, code: str) -> RegionalConsentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsentPreference) -> None:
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

    def list(self) -> list[RegionalConsentPreference]:
        out: list[RegionalConsentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consent_preference_store() -> RegionalConsentPreferenceStore:
    return MemoryRegionalConsentPreferenceStore(items={}, order=[])


@dataclass
class CachedRegionalConsentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsentPreferenceStore
    entries: dict[str, RegionalConsentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsentPreference]:
        return self.inner.list()


def new_cached_regional_consent_preference_store(
    inner: MemoryRegionalConsentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsentPreferenceStore:
    return CachedRegionalConsentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsentPreferenceQuery:
    """Selects regional consent preferences. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsentPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsentPreference]) -> list[RegionalConsentPreference]:
        matched: list[RegionalConsentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consent_preferences(
    store: RegionalConsentPreferenceStore,
    query: RegionalConsentPreferenceQuery,
) -> list[RegionalConsentPreference]:
    return query.apply(store.list())


@dataclass
class RegionalConsentPreferenceView:
    """How screens and exports show a regional consent preference."""

    code: str
    label: str
    summary: str
    contact_email: str
    partition: str
    schema_version: str
    locale: str
    updated_at_text: str
    duration_minutes: str
    row_count: str
    status_label: str


def to_regional_consent_preference_view(item: RegionalConsentPreference) -> RegionalConsentPreferenceView:
    return RegionalConsentPreferenceView(
        code=item.code,
        label=truncate(item.label, 40),
        summary=item.summary,
        contact_email=item.contact_email,
        partition=truncate(item.partition, 80),
        schema_version=str(item.schema_version),
        locale=truncate(item.locale, 64),
        updated_at_text=str(item.updated_at),
        duration_minutes=str(item.duration_minutes),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_regional_consent_preference_views(
    items: list[RegionalConsentPreference],
) -> list[RegionalConsentPreferenceView]:
    views: list[RegionalConsentPreferenceView] = []
    for item in items:
        views.append(to_regional_consent_preference_view(item))
    return views


def sum_regional_consent_preference_view(view: RegionalConsentPreferenceView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_updated_at = int(view.updated_at_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_schema_version) + float(parsed_updated_at) + float(parsed_duration_minutes)


@dataclass
class RegionalConsentPreferenceReport:
    """Totals of regional consent preferences by locale."""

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


def build_regional_consent_preference_report(
    title: str,
    items: list[RegionalConsentPreference],
    clock: Clock,
) -> RegionalConsentPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalConsentPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_consent_preference_code(code: str) -> str:
    """Puts a regional consent preference code in its canonical RCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCP-"):
        return clean
    return f"RCP-{clean.replace(' ', '-')}"


def regional_consent_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86115.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86115.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_consent_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_consent_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
