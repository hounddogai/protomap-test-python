"""Rolling analysis preferences: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class RollingAnalysisPreferenceStatus(StrEnum):
    """Where a rolling analysis preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingAnalysisPreference:
    """The record of a rolling analysis preference and its current status."""

    code: str
    name: str
    watermark: int
    unit: str
    source: str
    dataset_id: str
    version: int
    model_id: str
    status: RollingAnalysisPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAnalysisPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingAnalysisPreferenceStatus) -> bool:
        match self.status:
            case RollingAnalysisPreferenceStatus.PLANNED:
                return next_ == RollingAnalysisPreferenceStatus.SCHEDULED or next_ == RollingAnalysisPreferenceStatus.IN_PROGRESS
            case RollingAnalysisPreferenceStatus.SCHEDULED:
                match next_:
                    case RollingAnalysisPreferenceStatus.COMPLETED:
                        return True
                return False
            case RollingAnalysisPreferenceStatus.IN_PROGRESS:
                return next_ == RollingAnalysisPreferenceStatus.COMPLETED or next_ == RollingAnalysisPreferenceStatus.CANCELLED
            case RollingAnalysisPreferenceStatus.COMPLETED:
                match next_:
                    case RollingAnalysisPreferenceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAnalysisPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling analysis preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'rolling analysis preference'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.watermark) - float(self.version), 2)

    def copy(self) -> RollingAnalysisPreference:
        return RollingAnalysisPreference(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            unit=self.unit,
            source=self.source,
            dataset_id=self.dataset_id,
            version=self.version,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_analysis_preference(code: str, name: str) -> RollingAnalysisPreference:
    """Starts a rolling analysis preference in status planned."""
    return RollingAnalysisPreference(
        code=code,
        name=name,
        watermark=0,
        unit="",
        source="",
        dataset_id="",
        version=0,
        model_id="",
        status=RollingAnalysisPreferenceStatus.PLANNED,
    )


class RollingAnalysisPreferenceRule(Protocol):
    """A rule a rolling analysis preference must pass. Check returns its problems, or none."""

    def check(self, item: RollingAnalysisPreference) -> list[str]: ...


@dataclass
class RollingAnalysisPreferenceVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingAnalysisPreference) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingAnalysisPreferenceNameLengthRule:
    max_length: int

    def check(self, item: RollingAnalysisPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAnalysisPreferenceUnitLengthRule:
    max_length: int

    def check(self, item: RollingAnalysisPreference) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAnalysisPreferenceValidator:
    """Runs every rule of a rolling analysis preference."""

    rules: list[RollingAnalysisPreferenceRule]

    def validate(self, item: RollingAnalysisPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingAnalysisPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAnalysisPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_analysis_preference_validator() -> RollingAnalysisPreferenceValidator:
    return RollingAnalysisPreferenceValidator(
        rules=[RollingAnalysisPreferenceVersionRangeRule(min=255, max=1000), RollingAnalysisPreferenceNameLengthRule(max_length=120), RollingAnalysisPreferenceUnitLengthRule(max_length=86400)],
    )


class RollingAnalysisPreferenceStore(Protocol):
    """Keeps rolling analysis preferences by code."""

    def find(self, code: str) -> RollingAnalysisPreference | None: ...

    def save(self, item: RollingAnalysisPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAnalysisPreference]: ...


@dataclass
class MemoryRollingAnalysisPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAnalysisPreference]
    order: list[str]

    def find(self, code: str) -> RollingAnalysisPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAnalysisPreference) -> None:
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

    def list(self) -> list[RollingAnalysisPreference]:
        out: list[RollingAnalysisPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_analysis_preference_store() -> RollingAnalysisPreferenceStore:
    return MemoryRollingAnalysisPreferenceStore(items={}, order=[])


@dataclass
class CachedRollingAnalysisPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAnalysisPreferenceStore
    entries: dict[str, RollingAnalysisPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAnalysisPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAnalysisPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAnalysisPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAnalysisPreference]:
        return self.inner.list()


def new_cached_rolling_analysis_preference_store(
    inner: MemoryRollingAnalysisPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RollingAnalysisPreferenceStore:
    return CachedRollingAnalysisPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAnalysisPreferenceQuery:
    """Selects rolling analysis preferences. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAnalysisPreference) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAnalysisPreference]) -> list[RollingAnalysisPreference]:
        matched: list[RollingAnalysisPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_analysis_preferences(
    store: RollingAnalysisPreferenceStore,
    query: RollingAnalysisPreferenceQuery,
) -> list[RollingAnalysisPreference]:
    return query.apply(store.list())


@dataclass
class RollingAnalysisPreferenceView:
    """How screens and exports show a rolling analysis preference."""

    code: str
    name: str
    watermark_text: str
    unit: str
    source: str
    dataset_id: str
    version: str
    model_id: str
    status_label: str


def to_rolling_analysis_preference_view(item: RollingAnalysisPreference) -> RollingAnalysisPreferenceView:
    return RollingAnalysisPreferenceView(
        code=item.code,
        name=truncate(item.name, 80),
        watermark_text=str(item.watermark),
        unit=item.unit,
        source=item.source,
        dataset_id=truncate(item.dataset_id, 40),
        version=str(item.version),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_analysis_preference_views(
    items: list[RollingAnalysisPreference],
) -> list[RollingAnalysisPreferenceView]:
    views: list[RollingAnalysisPreferenceView] = []
    for item in items:
        views.append(to_rolling_analysis_preference_view(item))
    return views


def sum_rolling_analysis_preference_view(view: RollingAnalysisPreferenceView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_version = int(view.version)
    return float(parsed_watermark) + float(parsed_version)


def classify_rolling_analysis_preference(score: float) -> str:
    """Names the band a rolling analysis preference score falls in."""
    if score < 23.4:
        return "watch"
    if score < 29.8:
        return "low"
    if score < 73.8:
        return "medium"
    if score < 74.2:
        return "elevated"
    return "critical"


def rolling_analysis_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76346.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76346.0:
            break
        spent += amount
        accepted += 1
    return accepted
