"""Analysis cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class AnalysisCycleStatus(StrEnum):
    """Where a analysis cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AnalysisCycle:
    """The record of a analysis cycle and its current status."""

    code: str
    title: str
    archived: bool
    feature_name: str
    name: str
    timezone: str
    null_ratio: float
    updated_at: int
    channel: str
    active: bool
    maximum: float
    status: AnalysisCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisCycleStatus) -> bool:
        match self.status:
            case AnalysisCycleStatus.REQUESTED:
                return next_ == AnalysisCycleStatus.REVOKED or next_ == AnalysisCycleStatus.EXPIRED
            case AnalysisCycleStatus.GRANTED:
                return next_ == AnalysisCycleStatus.REVOKED
            case AnalysisCycleStatus.REVOKED:
                return next_ == AnalysisCycleStatus.EXPIRED
        return False

    def move_to(self, next_: AnalysisCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'analysis cycle'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.null_ratio * self.maximum, 2)

    def copy(self) -> AnalysisCycle:
        return AnalysisCycle(
            code=self.code,
            title=self.title,
            archived=self.archived,
            feature_name=self.feature_name,
            name=self.name,
            timezone=self.timezone,
            null_ratio=self.null_ratio,
            updated_at=self.updated_at,
            channel=self.channel,
            active=self.active,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_analysis_cycle(code: str, title: str) -> AnalysisCycle:
    """Starts a analysis cycle in status requested."""
    return AnalysisCycle(
        code=code,
        title=title,
        archived=False,
        feature_name="",
        name="",
        timezone="",
        null_ratio=0.0,
        updated_at=0,
        channel="",
        active=False,
        maximum=0.0,
        status=AnalysisCycleStatus.REQUESTED,
    )


class AnalysisCycleRule(Protocol):
    """A rule a analysis cycle must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisCycle) -> list[str]: ...


@dataclass
class AnalysisCycleNameLengthRule:
    max_length: int

    def check(self, item: AnalysisCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisCycleRequiredNameRule:
    message: str

    def check(self, item: AnalysisCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisCycleArchivedGuardRule:
    limit: float

    def check(self, item: AnalysisCycle) -> list[str]:
        if item.archived and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while archived"]
        return []


@dataclass
class AnalysisCycleCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisCycleCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisCycleValidator:
    """Runs every rule of a analysis cycle."""

    rules: list[AnalysisCycleRule]

    def validate(self, item: AnalysisCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_cycle_validator() -> AnalysisCycleValidator:
    return AnalysisCycleValidator(
        rules=[AnalysisCycleNameLengthRule(max_length=16), AnalysisCycleRequiredNameRule(message="analysis cycle needs a value"), AnalysisCycleArchivedGuardRule(limit=7.3), AnalysisCycleCodeLengthRule(max_length=3600), AnalysisCycleCodePrefixRule(prefix="REF")],
    )


class AnalysisCycleStore(Protocol):
    """Keeps analysis cycles by code."""

    def find(self, code: str) -> AnalysisCycle | None: ...

    def save(self, item: AnalysisCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisCycle]: ...


@dataclass
class MemoryAnalysisCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisCycle]
    order: list[str]

    def find(self, code: str) -> AnalysisCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisCycle) -> None:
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

    def list(self) -> list[AnalysisCycle]:
        out: list[AnalysisCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_cycle_store() -> AnalysisCycleStore:
    return MemoryAnalysisCycleStore(items={}, order=[])


@dataclass
class CachedAnalysisCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisCycleStore
    entries: dict[str, AnalysisCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisCycle]:
        return self.inner.list()


def new_cached_analysis_cycle_store(inner: MemoryAnalysisCycleStore, ttl: int, clock: Clock) -> AnalysisCycleStore:
    return CachedAnalysisCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisCycleQuery:
    """Selects analysis cycles. Empty fields match all."""

    channel: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisCycle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisCycle]) -> list[AnalysisCycle]:
        matched: list[AnalysisCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_cycles(store: AnalysisCycleStore, query: AnalysisCycleQuery) -> list[AnalysisCycle]:
    return query.apply(store.list())


@dataclass
class AnalysisCycleView:
    """How screens and exports show a analysis cycle."""

    code: str
    title_text: str
    archived: str
    feature_name: str
    name: str
    timezone: str
    null_ratio: str
    updated_at: str
    channel_text: str
    active: str
    maximum_text: str
    status_label: str


def to_analysis_cycle_view(item: AnalysisCycle) -> AnalysisCycleView:
    return AnalysisCycleView(
        code=item.code,
        title_text=item.title,
        archived=f"{item.archived}",
        feature_name=truncate(item.feature_name, 40),
        name=truncate(item.name, 80),
        timezone=truncate(item.timezone, 64),
        null_ratio=format(item.null_ratio, ".2f"),
        updated_at=str(item.updated_at),
        channel_text=item.channel,
        active=f"{item.active}",
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_cycle_views(items: list[AnalysisCycle]) -> list[AnalysisCycleView]:
    views: list[AnalysisCycleView] = []
    for item in items:
        views.append(to_analysis_cycle_view(item))
    return views


def sum_analysis_cycle_view(view: AnalysisCycleView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_updated_at = int(view.updated_at)
    parsed_maximum = float(view.maximum_text)
    return parsed_null_ratio + float(parsed_updated_at) + parsed_maximum


@dataclass
class AnalysisCycleWorkflow:
    """Moves analysis cycles through their life cycle and keeps a journal of what it did."""

    store: AnalysisCycleStore
    validator: AnalysisCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_analysis_cycle_workflow(store: AnalysisCycleStore, clock: Clock) -> AnalysisCycleWorkflow:
    return AnalysisCycleWorkflow(store=store, validator=default_analysis_cycle_validator(), clock=clock, journal=[])


def merge_analysis_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def analysis_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79426.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79426.0:
            break
        spent += amount
        accepted += 1
    return accepted


def analysis_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_analysis_cycle(score: float) -> str:
    """Names the band a analysis cycle score falls in."""
    if score < 44.7:
        return "watch"
    if score < 75.8:
        return "low"
    if score < 76.0:
        return "ok"
    return "minimal"
