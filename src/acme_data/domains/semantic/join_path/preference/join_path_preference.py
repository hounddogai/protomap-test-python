"""Join path preferences: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_variance.dimension_window import (
    DimensionWindow,
    dimension_window_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathPreferenceStatus(StrEnum):
    """Where a join path preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class JoinPathPreference:
    """A join path preference as the join path team keeps it."""

    code: str
    name: str
    feature_name: str
    bytes_scanned: int
    model_id: str
    ratio: float
    locale: str
    window_days: int
    expires_at: int
    score: float
    status: JoinPathPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: JoinPathPreferenceStatus) -> bool:
        match self.status:
            case JoinPathPreferenceStatus.IDLE:
                return next_ == JoinPathPreferenceStatus.STOPPED
            case JoinPathPreferenceStatus.WARMING:
                match next_:
                    case JoinPathPreferenceStatus.READY | JoinPathPreferenceStatus.STOPPED:
                        return True
                return False
            case JoinPathPreferenceStatus.READY:
                match next_:
                    case JoinPathPreferenceStatus.STOPPED:
                        return True
                return False
            case JoinPathPreferenceStatus.DRAINING:
                match next_:
                    case JoinPathPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.window_days) + self.ratio, 2)

    def copy(self) -> JoinPathPreference:
        return JoinPathPreference(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            bytes_scanned=self.bytes_scanned,
            model_id=self.model_id,
            ratio=self.ratio,
            locale=self.locale,
            window_days=self.window_days,
            expires_at=self.expires_at,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_join_path_preference(code: str, name: str) -> JoinPathPreference:
    """Starts a join path preference in status idle."""
    return JoinPathPreference(
        code=code,
        name=name,
        feature_name="",
        bytes_scanned=0,
        model_id="",
        ratio=0.0,
        locale="",
        window_days=0,
        expires_at=0,
        score=0.0,
        status=JoinPathPreferenceStatus.IDLE,
    )


class JoinPathPreferenceRule(Protocol):
    """A rule a join path preference must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathPreference) -> list[str]: ...


@dataclass
class JoinPathPreferenceBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathPreference) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathPreferenceRequiredFeatureNameRule:
    message: str

    def check(self, item: JoinPathPreference) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathPreferenceFeatureNameLengthRule:
    max_length: int

    def check(self, item: JoinPathPreference) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathPreferenceExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathPreference) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathPreferenceValidator:
    """Runs every rule of a join path preference."""

    rules: list[JoinPathPreferenceRule]

    def validate(self, item: JoinPathPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_preference_validator() -> JoinPathPreferenceValidator:
    return JoinPathPreferenceValidator(
        rules=[JoinPathPreferenceBytesScannedRangeRule(min=32, max=255), JoinPathPreferenceRequiredFeatureNameRule(message="join path preference needs this field"), JoinPathPreferenceCodeLengthRule(max_length=80), JoinPathPreferenceFeatureNameLengthRule(max_length=16), JoinPathPreferenceExpiresAtRangeRule(min=16, max=64)],
    )


class JoinPathPreferenceStore(Protocol):
    """Keeps join path preferences by code."""

    def find(self, code: str) -> JoinPathPreference | None: ...

    def save(self, item: JoinPathPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathPreference]: ...


@dataclass
class MemoryJoinPathPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathPreference]
    order: list[str]

    def find(self, code: str) -> JoinPathPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathPreference) -> None:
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

    def list(self) -> list[JoinPathPreference]:
        out: list[JoinPathPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_preference_store() -> JoinPathPreferenceStore:
    return MemoryJoinPathPreferenceStore(items={}, order=[])


@dataclass
class CachedJoinPathPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathPreferenceStore
    entries: dict[str, JoinPathPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathPreference]:
        return self.inner.list()


def new_cached_join_path_preference_store(
    inner: MemoryJoinPathPreferenceStore,
    ttl: int,
    clock: Clock,
) -> JoinPathPreferenceStore:
    return CachedJoinPathPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class JoinPathPreferenceQuery:
    """Selects join path preferences. Empty fields match all."""

    locale: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathPreference]) -> list[JoinPathPreference]:
        matched: list[JoinPathPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_preferences(
    store: JoinPathPreferenceStore,
    query: JoinPathPreferenceQuery,
) -> list[JoinPathPreference]:
    return query.apply(store.list())


@dataclass
class JoinPathPreferenceReport:
    """Totals of join path preferences by locale."""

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


def build_join_path_preference_report(
    title: str,
    items: list[JoinPathPreference],
    clock: Clock,
) -> JoinPathPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def join_path_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72285.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72285.0:
            break
        spent += amount
        accepted += 1
    return accepted


def join_path_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_dimension_windows_for_preference(items: list[DimensionWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_join_path_preferences_from_window(items: list[DimensionWindow]) -> list[JoinPathPreference]:
    out: list[JoinPathPreference] = []
    for item in items:
        derived = new_join_path_preference(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_join_path_preference(item: JoinPathPreference) -> float:
    return dimension_window_weight(7, True)
