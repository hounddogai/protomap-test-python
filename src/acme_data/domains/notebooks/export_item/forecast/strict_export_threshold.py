"""Strict export thresholds: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class StrictExportThresholdStatus(StrEnum):
    """Where a strict export threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictExportThreshold:
    """One strict export threshold, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    archived: bool
    batch_size: int
    duration_minutes: int
    rate: float
    status: StrictExportThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExportThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictExportThresholdStatus) -> bool:
        match self.status:
            case StrictExportThresholdStatus.NEW:
                return next_ == StrictExportThresholdStatus.DONE or next_ == StrictExportThresholdStatus.FAILED
            case StrictExportThresholdStatus.QUEUED:
                match next_:
                    case StrictExportThresholdStatus.RUNNING | StrictExportThresholdStatus.DONE:
                        return True
                return False
            case StrictExportThresholdStatus.RUNNING:
                return next_ == StrictExportThresholdStatus.DONE
            case StrictExportThresholdStatus.DONE:
                match next_:
                    case StrictExportThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExportThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict export threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.rate + float(self.created_at), 2)

    def copy(self) -> StrictExportThreshold:
        return StrictExportThreshold(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            archived=self.archived,
            batch_size=self.batch_size,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_export_threshold(code: str, label: str) -> StrictExportThreshold:
    """Starts a strict export threshold in status new."""
    return StrictExportThreshold(
        code=code,
        label=label,
        created_at=0,
        archived=False,
        batch_size=0,
        duration_minutes=0,
        rate=0.0,
        status=StrictExportThresholdStatus.NEW,
    )


class StrictExportThresholdRule(Protocol):
    """A rule a strict export threshold must pass. Check returns its problems, or none."""

    def check(self, item: StrictExportThreshold) -> list[str]: ...


@dataclass
class StrictExportThresholdCodeLengthRule:
    max_length: int

    def check(self, item: StrictExportThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExportThresholdCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictExportThreshold) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class StrictExportThresholdDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: StrictExportThreshold) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class StrictExportThresholdRequiredCodeRule:
    message: str

    def check(self, item: StrictExportThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictExportThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class StrictExportThresholdRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictExportThreshold) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictExportThresholdValidator:
    """Runs every rule of a strict export threshold."""

    rules: list[StrictExportThresholdRule]

    def validate(self, item: StrictExportThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictExportThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExportThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_export_threshold_validator() -> StrictExportThresholdValidator:
    return StrictExportThresholdValidator(
        rules=[StrictExportThresholdCodeLengthRule(max_length=120), StrictExportThresholdCreatedAtRangeRule(min=3600, max=3600), StrictExportThresholdDurationMinutesRangeRule(min=16, max=120), StrictExportThresholdRequiredCodeRule(message="strict export threshold needs this field"), StrictExportThresholdAllowedCodeRule(allowed=["manual", "fallback", "tiered"]), StrictExportThresholdRateRangeRule(min=0.4, max=1191.6)],
    )


class StrictExportThresholdStore(Protocol):
    """Keeps strict export thresholds by code."""

    def find(self, code: str) -> StrictExportThreshold | None: ...

    def save(self, item: StrictExportThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExportThreshold]: ...


@dataclass
class MemoryStrictExportThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExportThreshold]
    order: list[str]

    def find(self, code: str) -> StrictExportThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExportThreshold) -> None:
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

    def list(self) -> list[StrictExportThreshold]:
        out: list[StrictExportThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_export_threshold_store() -> StrictExportThresholdStore:
    return MemoryStrictExportThresholdStore(items={}, order=[])


@dataclass
class CachedStrictExportThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExportThresholdStore
    entries: dict[str, StrictExportThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExportThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExportThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExportThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExportThreshold]:
        return self.inner.list()


def new_cached_strict_export_threshold_store(
    inner: MemoryStrictExportThresholdStore,
    ttl: int,
    clock: Clock,
) -> StrictExportThresholdStore:
    return CachedStrictExportThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExportThresholdQuery:
    """Selects strict export thresholds. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExportThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExportThreshold]) -> list[StrictExportThreshold]:
        matched: list[StrictExportThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_export_thresholds(
    store: StrictExportThresholdStore,
    query: StrictExportThresholdQuery,
) -> list[StrictExportThreshold]:
    return query.apply(store.list())


@dataclass
class StrictExportThresholdView:
    """How screens and exports show a strict export threshold."""

    code: str
    label_text: str
    created_at: str
    archived: str
    batch_size: str
    duration_minutes: str
    rate: str
    status_label: str


def to_strict_export_threshold_view(item: StrictExportThreshold) -> StrictExportThresholdView:
    return StrictExportThresholdView(
        code=item.code,
        label_text=truncate(item.label, 120),
        created_at=str(item.created_at),
        archived=f"{item.archived}",
        batch_size=str(item.batch_size),
        duration_minutes=str(item.duration_minutes),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_export_threshold_views(items: list[StrictExportThreshold]) -> list[StrictExportThresholdView]:
    views: list[StrictExportThresholdView] = []
    for item in items:
        views.append(to_strict_export_threshold_view(item))
    return views


def sum_strict_export_threshold_view(view: StrictExportThresholdView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_batch_size = int(view.batch_size)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_created_at) + float(parsed_batch_size) + float(parsed_duration_minutes)


def merge_strict_export_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_export_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
