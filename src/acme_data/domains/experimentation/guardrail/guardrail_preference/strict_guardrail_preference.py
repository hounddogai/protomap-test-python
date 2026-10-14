"""Strict guardrail preferences: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictGuardrailPreferenceStatus(StrEnum):
    """Where a strict guardrail preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictGuardrailPreference:
    """The record of a strict guardrail preference and its current status."""

    code: str
    name: str
    bytes_scanned: int
    maximum: float
    source: str
    grace_days: int
    ends_at: int
    label: str
    status: StrictGuardrailPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGuardrailPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictGuardrailPreferenceStatus) -> bool:
        match self.status:
            case StrictGuardrailPreferenceStatus.DRAFT:
                return next_ == StrictGuardrailPreferenceStatus.PENDING or next_ == StrictGuardrailPreferenceStatus.SUSPENDED
            case StrictGuardrailPreferenceStatus.PENDING:
                return next_ == StrictGuardrailPreferenceStatus.ACTIVE or next_ == StrictGuardrailPreferenceStatus.CLOSED
            case StrictGuardrailPreferenceStatus.ACTIVE:
                return next_ == StrictGuardrailPreferenceStatus.SUSPENDED or next_ == StrictGuardrailPreferenceStatus.CLOSED
            case StrictGuardrailPreferenceStatus.SUSPENDED:
                match next_:
                    case StrictGuardrailPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictGuardrailPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict guardrail preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'strict guardrail preference'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.ends_at) - self.maximum, 2)

    def copy(self) -> StrictGuardrailPreference:
        return StrictGuardrailPreference(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            maximum=self.maximum,
            source=self.source,
            grace_days=self.grace_days,
            ends_at=self.ends_at,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_guardrail_preference(code: str, name: str) -> StrictGuardrailPreference:
    """Starts a strict guardrail preference in status draft."""
    return StrictGuardrailPreference(
        code=code,
        name=name,
        bytes_scanned=0,
        maximum=0.0,
        source="",
        grace_days=0,
        ends_at=0,
        label="",
        status=StrictGuardrailPreferenceStatus.DRAFT,
    )


class StrictGuardrailPreferenceRule(Protocol):
    """A rule a strict guardrail preference must pass. Check returns its problems, or none."""

    def check(self, item: StrictGuardrailPreference) -> list[str]: ...


@dataclass
class StrictGuardrailPreferenceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictGuardrailPreference) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class StrictGuardrailPreferenceRequiredNameRule:
    message: str

    def check(self, item: StrictGuardrailPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGuardrailPreferenceAllowedSourceRule:
    allowed: list[str]

    def check(self, item: StrictGuardrailPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is missing"]
        return []


@dataclass
class StrictGuardrailPreferenceRequiredLabelRule:
    message: str

    def check(self, item: StrictGuardrailPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGuardrailPreferenceNameLengthRule:
    max_length: int

    def check(self, item: StrictGuardrailPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGuardrailPreferenceValidator:
    """Runs every rule of a strict guardrail preference."""

    rules: list[StrictGuardrailPreferenceRule]

    def validate(self, item: StrictGuardrailPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictGuardrailPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGuardrailPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_guardrail_preference_validator() -> StrictGuardrailPreferenceValidator:
    return StrictGuardrailPreferenceValidator(
        rules=[StrictGuardrailPreferenceGraceDaysRangeRule(min=32, max=86400), StrictGuardrailPreferenceRequiredNameRule(message="strict guardrail preference needs this field"), StrictGuardrailPreferenceAllowedSourceRule(allowed=["default", "adaptive"]), StrictGuardrailPreferenceRequiredLabelRule(message="strict guardrail preference needs a value"), StrictGuardrailPreferenceNameLengthRule(max_length=255)],
    )


class StrictGuardrailPreferenceStore(Protocol):
    """Keeps strict guardrail preferences by code."""

    def find(self, code: str) -> StrictGuardrailPreference | None: ...

    def save(self, item: StrictGuardrailPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictGuardrailPreference]: ...


@dataclass
class MemoryStrictGuardrailPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictGuardrailPreference]
    order: list[str]

    def find(self, code: str) -> StrictGuardrailPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictGuardrailPreference) -> None:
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

    def list(self) -> list[StrictGuardrailPreference]:
        out: list[StrictGuardrailPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_guardrail_preference_store() -> StrictGuardrailPreferenceStore:
    return MemoryStrictGuardrailPreferenceStore(items={}, order=[])


@dataclass
class CachedStrictGuardrailPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictGuardrailPreferenceStore
    entries: dict[str, StrictGuardrailPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictGuardrailPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictGuardrailPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictGuardrailPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictGuardrailPreference]:
        return self.inner.list()


def new_cached_strict_guardrail_preference_store(
    inner: MemoryStrictGuardrailPreferenceStore,
    ttl: int,
    clock: Clock,
) -> StrictGuardrailPreferenceStore:
    return CachedStrictGuardrailPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictGuardrailPreferenceQuery:
    """Selects strict guardrail preferences. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictGuardrailPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictGuardrailPreference]) -> list[StrictGuardrailPreference]:
        matched: list[StrictGuardrailPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_guardrail_preferences(
    store: StrictGuardrailPreferenceStore,
    query: StrictGuardrailPreferenceQuery,
) -> list[StrictGuardrailPreference]:
    return query.apply(store.list())


@dataclass
class StrictGuardrailPreferenceView:
    """How screens and exports show a strict guardrail preference."""

    code_text: str
    name_text: str
    bytes_scanned_text: str
    maximum: str
    source_text: str
    grace_days: str
    ends_at_text: str
    label: str
    status_label: str


def to_strict_guardrail_preference_view(item: StrictGuardrailPreference) -> StrictGuardrailPreferenceView:
    return StrictGuardrailPreferenceView(
        code_text=item.code,
        name_text=item.name,
        bytes_scanned_text=str(item.bytes_scanned),
        maximum=format(item.maximum, ".2f"),
        source_text=item.source,
        grace_days=str(item.grace_days),
        ends_at_text=str(item.ends_at),
        label=truncate(item.label, 120),
        status_label=f"{item.status}".upper(),
    )


def to_strict_guardrail_preference_views(
    items: list[StrictGuardrailPreference],
) -> list[StrictGuardrailPreferenceView]:
    views: list[StrictGuardrailPreferenceView] = []
    for item in items:
        views.append(to_strict_guardrail_preference_view(item))
    return views


def sum_strict_guardrail_preference_view(view: StrictGuardrailPreferenceView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_maximum = float(view.maximum)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_bytes_scanned) + parsed_maximum + float(parsed_grace_days)


@dataclass
class StrictGuardrailPreferenceReport:
    """Totals of strict guardrail preferences by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_strict_guardrail_preference_report(
    title: str,
    items: list[StrictGuardrailPreference],
    clock: Clock,
) -> StrictGuardrailPreferenceReport:
    groups: dict[str, list[StrictGuardrailPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictGuardrailPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return StrictGuardrailPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictGuardrailPreferenceDesk:
    """Moves strict guardrail preferences through their life cycle and keeps a journal of what it did."""

    store: StrictGuardrailPreferenceStore
    validator: StrictGuardrailPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict guardrail preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictGuardrailPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict guardrail preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictGuardrailPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_guardrail_preference_desk(
    store: StrictGuardrailPreferenceStore,
    clock: Clock,
) -> StrictGuardrailPreferenceDesk:
    return StrictGuardrailPreferenceDesk(
        store=store,
        validator=default_strict_guardrail_preference_validator(),
        clock=clock,
        journal=[],
    )


def strict_guardrail_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_guardrail_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_strict_guardrail_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
