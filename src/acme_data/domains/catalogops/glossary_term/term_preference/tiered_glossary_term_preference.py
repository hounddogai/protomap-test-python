"""Tiered glossary term preferences: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredGlossaryTermPreferenceStatus(StrEnum):
    """Where a tiered glossary term preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredGlossaryTermPreference:
    """The record of a tiered glossary term preference and its current status."""

    code: str
    label: str
    accuracy: float
    floor_value: float
    unit: str
    ceiling: float
    amount: float
    attributes: dict[str, str]
    expires_at: int
    score: float
    archived: bool
    status: TieredGlossaryTermPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGlossaryTermPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredGlossaryTermPreferenceStatus) -> bool:
        match self.status:
            case TieredGlossaryTermPreferenceStatus.REQUESTED:
                match next_:
                    case TieredGlossaryTermPreferenceStatus.REVOKED:
                        return True
                return False
            case TieredGlossaryTermPreferenceStatus.GRANTED:
                match next_:
                    case TieredGlossaryTermPreferenceStatus.REVOKED:
                        return True
                return False
            case TieredGlossaryTermPreferenceStatus.REVOKED:
                return next_ == TieredGlossaryTermPreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: TieredGlossaryTermPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered glossary term preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered glossary term preference'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(self.amount + float(self.expires_at), 2)

    def copy(self) -> TieredGlossaryTermPreference:
        return TieredGlossaryTermPreference(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            floor_value=self.floor_value,
            unit=self.unit,
            ceiling=self.ceiling,
            amount=self.amount,
            attributes=self.attributes,
            expires_at=self.expires_at,
            score=self.score,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_glossary_term_preference(code: str, label: str) -> TieredGlossaryTermPreference:
    """Starts a tiered glossary term preference in status requested."""
    return TieredGlossaryTermPreference(
        code=code,
        label=label,
        accuracy=0.0,
        floor_value=0.0,
        unit="",
        ceiling=0.0,
        amount=0.0,
        attributes={},
        expires_at=0,
        score=0.0,
        archived=False,
        status=TieredGlossaryTermPreferenceStatus.REQUESTED,
    )


class TieredGlossaryTermPreferenceRule(Protocol):
    """A rule a tiered glossary term preference must pass. Check returns its problems, or none."""

    def check(self, item: TieredGlossaryTermPreference) -> list[str]: ...


@dataclass
class TieredGlossaryTermPreferenceRequiredLabelRule:
    message: str

    def check(self, item: TieredGlossaryTermPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGlossaryTermPreferenceRequiredUnitRule:
    message: str

    def check(self, item: TieredGlossaryTermPreference) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGlossaryTermPreferenceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: TieredGlossaryTermPreference) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class TieredGlossaryTermPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: TieredGlossaryTermPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGlossaryTermPreferenceAllowedUnitRule:
    allowed: list[str]

    def check(self, item: TieredGlossaryTermPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is blocked"]
        return []


@dataclass
class TieredGlossaryTermPreferenceValidator:
    """Runs every rule of a tiered glossary term preference."""

    rules: list[TieredGlossaryTermPreferenceRule]

    def validate(self, item: TieredGlossaryTermPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredGlossaryTermPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGlossaryTermPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_glossary_term_preference_validator() -> TieredGlossaryTermPreferenceValidator:
    return TieredGlossaryTermPreferenceValidator(
        rules=[TieredGlossaryTermPreferenceRequiredLabelRule(message="tiered glossary term preference needs this field"), TieredGlossaryTermPreferenceRequiredUnitRule(message="tiered glossary term preference needs this field"), TieredGlossaryTermPreferenceFloorValueRangeRule(min=0.4, max=761.2), TieredGlossaryTermPreferenceLabelLengthRule(max_length=1000), TieredGlossaryTermPreferenceAllowedUnitRule(allowed=["default", "manual", "tiered"])],
    )


class TieredGlossaryTermPreferenceStore(Protocol):
    """Keeps tiered glossary term preferences by code."""

    def find(self, code: str) -> TieredGlossaryTermPreference | None: ...

    def save(self, item: TieredGlossaryTermPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGlossaryTermPreference]: ...


@dataclass
class MemoryTieredGlossaryTermPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGlossaryTermPreference]
    order: list[str]

    def find(self, code: str) -> TieredGlossaryTermPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGlossaryTermPreference) -> None:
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

    def list(self) -> list[TieredGlossaryTermPreference]:
        out: list[TieredGlossaryTermPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_glossary_term_preference_store() -> TieredGlossaryTermPreferenceStore:
    return MemoryTieredGlossaryTermPreferenceStore(items={}, order=[])


@dataclass
class CachedTieredGlossaryTermPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGlossaryTermPreferenceStore
    entries: dict[str, TieredGlossaryTermPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGlossaryTermPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGlossaryTermPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGlossaryTermPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGlossaryTermPreference]:
        return self.inner.list()


def new_cached_tiered_glossary_term_preference_store(
    inner: MemoryTieredGlossaryTermPreferenceStore,
    ttl: int,
    clock: Clock,
) -> TieredGlossaryTermPreferenceStore:
    return CachedTieredGlossaryTermPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGlossaryTermPreferenceQuery:
    """Selects tiered glossary term preferences. Empty fields match all."""

    unit: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGlossaryTermPreference) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGlossaryTermPreference]) -> list[TieredGlossaryTermPreference]:
        matched: list[TieredGlossaryTermPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_glossary_term_preferences(
    store: TieredGlossaryTermPreferenceStore,
    query: TieredGlossaryTermPreferenceQuery,
) -> list[TieredGlossaryTermPreference]:
    return query.apply(store.list())


@dataclass
class TieredGlossaryTermPreferenceView:
    """How screens and exports show a tiered glossary term preference."""

    code: str
    label: str
    accuracy: str
    floor_value: str
    unit: str
    ceiling: str
    amount_text: str
    expires_at: str
    score: str
    archived_text: str
    status_label: str


def to_tiered_glossary_term_preference_view(item: TieredGlossaryTermPreference) -> TieredGlossaryTermPreferenceView:
    return TieredGlossaryTermPreferenceView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 40),
        accuracy=format(item.accuracy, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        unit=item.unit,
        ceiling=format(item.ceiling, ".2f"),
        amount_text=format(item.amount, ".2f"),
        expires_at=str(item.expires_at),
        score=format(item.score, ".2f"),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_tiered_glossary_term_preference_views(
    items: list[TieredGlossaryTermPreference],
) -> list[TieredGlossaryTermPreferenceView]:
    views: list[TieredGlossaryTermPreferenceView] = []
    for item in items:
        views.append(to_tiered_glossary_term_preference_view(item))
    return views


def sum_tiered_glossary_term_preference_view(view: TieredGlossaryTermPreferenceView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_floor_value = float(view.floor_value)
    parsed_ceiling = float(view.ceiling)
    return parsed_accuracy + parsed_floor_value + parsed_ceiling


def classify_tiered_glossary_term_preference(score: float) -> str:
    """Names the band a tiered glossary term preference score falls in."""
    if score < 35.3:
        return "high"
    if score < 43.0:
        return "watch"
    return "minimal"


def tiered_glossary_term_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_glossary_term_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-glossary-term-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_glossary_term_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
