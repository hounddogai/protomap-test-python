"""Analysis preferences: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisPreferenceStatus(StrEnum):
    """Where a analysis preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AnalysisPreference:
    """A analysis preference. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    ends_at: int
    expires_at: int
    summary: str
    feature_name: str
    priority: int
    drift: float
    pinned: bool
    status: AnalysisPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AnalysisPreferenceStatus) -> bool:
        match self.status:
            case AnalysisPreferenceStatus.DRAFT:
                match next_:
                    case AnalysisPreferenceStatus.CLOSED:
                        return True
                return False
            case AnalysisPreferenceStatus.PENDING:
                match next_:
                    case AnalysisPreferenceStatus.CLOSED:
                        return True
                return False
            case AnalysisPreferenceStatus.ACTIVE:
                match next_:
                    case AnalysisPreferenceStatus.SUSPENDED:
                        return True
                return False
            case AnalysisPreferenceStatus.SUSPENDED:
                return next_ == AnalysisPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: AnalysisPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(float(self.version) + self.drift, 2)

    def copy(self) -> AnalysisPreference:
        return AnalysisPreference(
            code=self.code,
            name=self.name,
            version=self.version,
            ends_at=self.ends_at,
            expires_at=self.expires_at,
            summary=self.summary,
            feature_name=self.feature_name,
            priority=self.priority,
            drift=self.drift,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_preference(code: str, name: str) -> AnalysisPreference:
    """Starts a analysis preference in status draft."""
    return AnalysisPreference(
        code=code,
        name=name,
        version=0,
        ends_at=0,
        expires_at=0,
        summary="",
        feature_name="",
        priority=0,
        drift=0.0,
        pinned=False,
        status=AnalysisPreferenceStatus.DRAFT,
    )


class AnalysisPreferenceRule(Protocol):
    """A rule a analysis preference must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisPreference) -> list[str]: ...


@dataclass
class AnalysisPreferenceNameLengthRule:
    max_length: int

    def check(self, item: AnalysisPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisPreferencePriorityRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisPreference) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class AnalysisPreferenceValidator:
    """Runs every rule of a analysis preference."""

    rules: list[AnalysisPreferenceRule]

    def validate(self, item: AnalysisPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_preference_validator() -> AnalysisPreferenceValidator:
    return AnalysisPreferenceValidator(
        rules=[AnalysisPreferenceNameLengthRule(max_length=1000), AnalysisPreferenceCodeLengthRule(max_length=80), AnalysisPreferencePriorityRangeRule(min=120, max=1000)],
    )


class AnalysisPreferenceStore(Protocol):
    """Keeps analysis preferences by code."""

    def find(self, code: str) -> AnalysisPreference | None: ...

    def save(self, item: AnalysisPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisPreference]: ...


@dataclass
class MemoryAnalysisPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisPreference]
    order: list[str]

    def find(self, code: str) -> AnalysisPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisPreference) -> None:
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

    def list(self) -> list[AnalysisPreference]:
        out: list[AnalysisPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_preference_store() -> AnalysisPreferenceStore:
    return MemoryAnalysisPreferenceStore(items={}, order=[])


@dataclass
class CachedAnalysisPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisPreferenceStore
    entries: dict[str, AnalysisPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisPreference]:
        return self.inner.list()


def new_cached_analysis_preference_store(
    inner: MemoryAnalysisPreferenceStore,
    ttl: int,
    clock: Clock,
) -> AnalysisPreferenceStore:
    return CachedAnalysisPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AnalysisPreferenceQuery:
    """Selects analysis preferences. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisPreference]) -> list[AnalysisPreference]:
        matched: list[AnalysisPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_preferences(
    store: AnalysisPreferenceStore,
    query: AnalysisPreferenceQuery,
) -> list[AnalysisPreference]:
    return query.apply(store.list())


@dataclass
class AnalysisPreferenceReport:
    """Totals of analysis preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_analysis_preference_report(
    title: str,
    items: list[AnalysisPreference],
    clock: Clock,
) -> AnalysisPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisPreferenceService:
    """Moves analysis preferences through their life cycle and keeps a journal of what it did."""

    store: AnalysisPreferenceStore
    validator: AnalysisPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_analysis_preference_service(store: AnalysisPreferenceStore, clock: Clock) -> AnalysisPreferenceService:
    return AnalysisPreferenceService(
        store=store,
        validator=default_analysis_preference_validator(),
        clock=clock,
        journal=[],
    )


def analysis_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_analysis_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def analysis_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_analysis_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
