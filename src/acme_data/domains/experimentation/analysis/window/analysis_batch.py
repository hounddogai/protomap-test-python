"""Analysis batches: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class AnalysisBatchStatus(StrEnum):
    """Where a analysis batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AnalysisBatch:
    """A analysis batch as the analysis team keeps it."""

    code: str
    title: str
    sample_rate: float
    notes: str
    expires_at: int
    name: str
    locale: str
    status: AnalysisBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AnalysisBatchStatus) -> bool:
        match self.status:
            case AnalysisBatchStatus.IDLE:
                match next_:
                    case AnalysisBatchStatus.WARMING | AnalysisBatchStatus.STOPPED:
                        return True
                return False
            case AnalysisBatchStatus.WARMING:
                return next_ == AnalysisBatchStatus.DRAINING
            case AnalysisBatchStatus.READY:
                return next_ == AnalysisBatchStatus.DRAINING
            case AnalysisBatchStatus.DRAINING:
                match next_:
                    case AnalysisBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(self.sample_rate + float(self.expires_at), 2)

    def copy(self) -> AnalysisBatch:
        return AnalysisBatch(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            notes=self.notes,
            expires_at=self.expires_at,
            name=self.name,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_analysis_batch(code: str, title: str) -> AnalysisBatch:
    """Starts a analysis batch in status idle."""
    return AnalysisBatch(
        code=code,
        title=title,
        sample_rate=0.0,
        notes="",
        expires_at=0,
        name="",
        locale="",
        status=AnalysisBatchStatus.IDLE,
    )


class AnalysisBatchRule(Protocol):
    """A rule a analysis batch must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisBatch) -> list[str]: ...


@dataclass
class AnalysisBatchSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisBatch) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisBatchRequiredNotesRule:
    message: str

    def check(self, item: AnalysisBatch) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisBatchNameLengthRule:
    max_length: int

    def check(self, item: AnalysisBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisBatchTitleLengthRule:
    max_length: int

    def check(self, item: AnalysisBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisBatchRequiredTitleRule:
    message: str

    def check(self, item: AnalysisBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisBatchValidator:
    """Runs every rule of a analysis batch."""

    rules: list[AnalysisBatchRule]

    def validate(self, item: AnalysisBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_batch_validator() -> AnalysisBatchValidator:
    return AnalysisBatchValidator(
        rules=[AnalysisBatchSampleRateRangeRule(min=0.8, max=151.1), AnalysisBatchRequiredNotesRule(message="analysis batch needs a value"), AnalysisBatchNameLengthRule(max_length=120), AnalysisBatchTitleLengthRule(max_length=86400), AnalysisBatchRequiredTitleRule(message="analysis batch needs an entry")],
    )


class AnalysisBatchStore(Protocol):
    """Keeps analysis batches by code."""

    def find(self, code: str) -> AnalysisBatch | None: ...

    def save(self, item: AnalysisBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisBatch]: ...


@dataclass
class MemoryAnalysisBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisBatch]
    order: list[str]

    def find(self, code: str) -> AnalysisBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisBatch) -> None:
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

    def list(self) -> list[AnalysisBatch]:
        out: list[AnalysisBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_batch_store() -> AnalysisBatchStore:
    return MemoryAnalysisBatchStore(items={}, order=[])


@dataclass
class CachedAnalysisBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisBatchStore
    entries: dict[str, AnalysisBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisBatch]:
        return self.inner.list()


def new_cached_analysis_batch_store(inner: MemoryAnalysisBatchStore, ttl: int, clock: Clock) -> AnalysisBatchStore:
    return CachedAnalysisBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisBatchQuery:
    """Selects analysis batches. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisBatch]) -> list[AnalysisBatch]:
        matched: list[AnalysisBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_batches(store: AnalysisBatchStore, query: AnalysisBatchQuery) -> list[AnalysisBatch]:
    return query.apply(store.list())


@dataclass
class AnalysisBatchView:
    """How screens and exports show a analysis batch."""

    code_text: str
    title: str
    sample_rate_text: str
    notes: str
    expires_at_text: str
    name: str
    locale: str
    status_label: str


def to_analysis_batch_view(item: AnalysisBatch) -> AnalysisBatchView:
    return AnalysisBatchView(
        code_text=item.code,
        title=item.title,
        sample_rate_text=format(item.sample_rate, ".2f"),
        notes=truncate(item.notes, 120),
        expires_at_text=str(item.expires_at),
        name=item.name,
        locale=truncate(item.locale, 80),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_batch_views(items: list[AnalysisBatch]) -> list[AnalysisBatchView]:
    views: list[AnalysisBatchView] = []
    for item in items:
        views.append(to_analysis_batch_view(item))
    return views


def sum_analysis_batch_view(view: AnalysisBatchView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_sample_rate + float(parsed_expires_at)


def analysis_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_analysis_batch_code(code: str) -> str:
    """Puts a analysis batch code in its canonical AB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AB-"):
        return clean
    return f"AB-{clean.replace(' ', '-')}"


def classify_analysis_batch(score: float) -> str:
    """Names the band a analysis batch score falls in."""
    if score < 3.7:
        return "low"
    if score < 30.2:
        return "elevated"
    if score < 72.3:
        return "medium"
    if score < 81.3:
        return "ok"
    return "critical"
