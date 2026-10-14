"""Experiment scores: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ExperimentScoreStatus(StrEnum):
    """Where a experiment score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentScore:
    """A experiment score as the experiment team keeps it."""

    code: str
    title: str
    unit: str
    column: str
    threshold: float
    minimum: float
    row_count: int
    sample_rate: float
    source: str
    duration_minutes: int
    status: ExperimentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentScoreStatus) -> bool:
        match self.status:
            case ExperimentScoreStatus.REQUESTED:
                match next_:
                    case ExperimentScoreStatus.REVOKED | ExperimentScoreStatus.EXPIRED:
                        return True
                return False
            case ExperimentScoreStatus.GRANTED:
                return next_ == ExperimentScoreStatus.REVOKED or next_ == ExperimentScoreStatus.EXPIRED
            case ExperimentScoreStatus.REVOKED:
                return next_ == ExperimentScoreStatus.EXPIRED
        return False

    def move_to(self, next_: ExperimentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(self.minimum * float(self.duration_minutes), 2)

    def copy(self) -> ExperimentScore:
        return ExperimentScore(
            code=self.code,
            title=self.title,
            unit=self.unit,
            column=self.column,
            threshold=self.threshold,
            minimum=self.minimum,
            row_count=self.row_count,
            sample_rate=self.sample_rate,
            source=self.source,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_experiment_score(code: str, title: str) -> ExperimentScore:
    """Starts a experiment score in status requested."""
    return ExperimentScore(
        code=code,
        title=title,
        unit="",
        column="",
        threshold=0.0,
        minimum=0.0,
        row_count=0,
        sample_rate=0.0,
        source="",
        duration_minutes=0,
        status=ExperimentScoreStatus.REQUESTED,
    )


class ExperimentScoreRule(Protocol):
    """A rule a experiment score must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentScore) -> list[str]: ...


@dataclass
class ExperimentScoreSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentScore) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentScoreTitleLengthRule:
    max_length: int

    def check(self, item: ExperimentScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentScoreThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentScore) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentScoreRequiredTitleRule:
    message: str

    def check(self, item: ExperimentScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentScoreRequiredColumnRule:
    message: str

    def check(self, item: ExperimentScore) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentScoreValidator:
    """Runs every rule of a experiment score."""

    rules: list[ExperimentScoreRule]

    def validate(self, item: ExperimentScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_score_validator() -> ExperimentScoreValidator:
    return ExperimentScoreValidator(
        rules=[ExperimentScoreSampleRateRangeRule(min=1.3, max=1749.2), ExperimentScoreTitleLengthRule(max_length=16), ExperimentScoreThresholdRangeRule(min=1.4, max=2361.9), ExperimentScoreRequiredTitleRule(message="experiment score needs a value"), ExperimentScoreRequiredColumnRule(message="experiment score needs an entry")],
    )


class ExperimentScoreStore(Protocol):
    """Keeps experiment scores by code."""

    def find(self, code: str) -> ExperimentScore | None: ...

    def save(self, item: ExperimentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentScore]: ...


@dataclass
class MemoryExperimentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentScore]
    order: list[str]

    def find(self, code: str) -> ExperimentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentScore) -> None:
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

    def list(self) -> list[ExperimentScore]:
        out: list[ExperimentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_score_store() -> ExperimentScoreStore:
    return MemoryExperimentScoreStore(items={}, order=[])


@dataclass
class CachedExperimentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentScoreStore
    entries: dict[str, ExperimentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentScore]:
        return self.inner.list()


def new_cached_experiment_score_store(
    inner: MemoryExperimentScoreStore,
    ttl: int,
    clock: Clock,
) -> ExperimentScoreStore:
    return CachedExperimentScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentScoreQuery:
    """Selects experiment scores. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentScore) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentScore]) -> list[ExperimentScore]:
        matched: list[ExperimentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_scores(store: ExperimentScoreStore, query: ExperimentScoreQuery) -> list[ExperimentScore]:
    return query.apply(store.list())


@dataclass
class ExperimentScoreView:
    """How screens and exports show a experiment score."""

    code: str
    title: str
    unit: str
    column_text: str
    threshold: str
    minimum: str
    row_count: str
    sample_rate: str
    source: str
    duration_minutes_text: str
    status_label: str


def to_experiment_score_view(item: ExperimentScore) -> ExperimentScoreView:
    return ExperimentScoreView(
        code=item.code,
        title=item.title,
        unit=truncate(item.unit, 80),
        column_text=item.column,
        threshold=format(item.threshold, ".2f"),
        minimum=format(item.minimum, ".2f"),
        row_count=str(item.row_count),
        sample_rate=format(item.sample_rate, ".2f"),
        source=item.source,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_score_views(items: list[ExperimentScore]) -> list[ExperimentScoreView]:
    views: list[ExperimentScoreView] = []
    for item in items:
        views.append(to_experiment_score_view(item))
    return views


def sum_experiment_score_view(view: ExperimentScoreView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_minimum = float(view.minimum)
    parsed_row_count = int(view.row_count)
    return parsed_threshold + parsed_minimum + float(parsed_row_count)


def classify_experiment_score(score: float) -> str:
    """Names the band a experiment score score falls in."""
    if score < 24.5:
        return "critical"
    if score < 97.6:
        return "low"
    return "high"


def normalize_experiment_score_code(code: str) -> str:
    """Puts a experiment score code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"
