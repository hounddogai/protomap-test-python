"""Incident baselines: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.rollup.profile_rollup import ProfileRollup, profile_rollup_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IncidentBaselineStatus(StrEnum):
    """Where a incident baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IncidentBaseline:
    """One incident baseline, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    row_count: int
    archived: bool
    status: IncidentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IncidentBaselineStatus) -> bool:
        match self.status:
            case IncidentBaselineStatus.OPEN:
                return next_ == IncidentBaselineStatus.REOPENED
            case IncidentBaselineStatus.IN_REVIEW:
                return next_ == IncidentBaselineStatus.RESOLVED or next_ == IncidentBaselineStatus.REOPENED
            case IncidentBaselineStatus.RESOLVED:
                match next_:
                    case IncidentBaselineStatus.ARCHIVED:
                        return True
                return False
            case IncidentBaselineStatus.REOPENED:
                return next_ == IncidentBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: IncidentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'incident baseline'} {self.code}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> IncidentBaseline:
        return IncidentBaseline(
            code=self.code,
            title=self.title,
            description=self.description,
            row_count=self.row_count,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_incident_baseline(code: str, title: str) -> IncidentBaseline:
    """Starts a incident baseline in status open."""
    return IncidentBaseline(
        code=code,
        title=title,
        description="",
        row_count=0,
        archived=False,
        status=IncidentBaselineStatus.OPEN,
    )


class IncidentBaselineRule(Protocol):
    """A rule a incident baseline must pass. Check returns its problems, or none."""

    def check(self, item: IncidentBaseline) -> list[str]: ...


@dataclass
class IncidentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: IncidentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentBaselineRowCountRangeRule:
    min: int
    max: int

    def check(self, item: IncidentBaseline) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentBaselineRequiredDescriptionRule:
    message: str

    def check(self, item: IncidentBaseline) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentBaselineValidator:
    """Runs every rule of a incident baseline."""

    rules: list[IncidentBaselineRule]

    def validate(self, item: IncidentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_baseline_validator() -> IncidentBaselineValidator:
    return IncidentBaselineValidator(
        rules=[IncidentBaselineCodePrefixRule(prefix="OPS"), IncidentBaselineRowCountRangeRule(min=120, max=1000), IncidentBaselineRequiredDescriptionRule(message="incident baseline needs an entry")],
    )


class IncidentBaselineStore(Protocol):
    """Keeps incident baselines by code."""

    def find(self, code: str) -> IncidentBaseline | None: ...

    def save(self, item: IncidentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentBaseline]: ...


@dataclass
class MemoryIncidentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentBaseline]
    order: list[str]

    def find(self, code: str) -> IncidentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentBaseline) -> None:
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

    def list(self) -> list[IncidentBaseline]:
        out: list[IncidentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_baseline_store() -> IncidentBaselineStore:
    return MemoryIncidentBaselineStore(items={}, order=[])


@dataclass
class CachedIncidentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentBaselineStore
    entries: dict[str, IncidentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentBaseline]:
        return self.inner.list()


def new_cached_incident_baseline_store(
    inner: MemoryIncidentBaselineStore,
    ttl: int,
    clock: Clock,
) -> IncidentBaselineStore:
    return CachedIncidentBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentBaselineQuery:
    """Selects incident baselines. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentBaseline]) -> list[IncidentBaseline]:
        matched: list[IncidentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_baselines(store: IncidentBaselineStore, query: IncidentBaselineQuery) -> list[IncidentBaseline]:
    return query.apply(store.list())


@dataclass
class IncidentBaselineManager:
    """Moves incident baselines through their life cycle and keeps a journal of what it did."""

    store: IncidentBaselineStore
    validator: IncidentBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_incident_baseline_manager(store: IncidentBaselineStore, clock: Clock) -> IncidentBaselineManager:
    return IncidentBaselineManager(
        store=store,
        validator=default_incident_baseline_validator(),
        clock=clock,
        journal=[],
    )


def probe_incident_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_incident_baseline(score: float) -> str:
    """Names the band a incident baseline score falls in."""
    if score < 31.8:
        return "medium"
    if score < 35.6:
        return "elevated"
    if score < 37.7:
        return "minimal"
    return "low"


def summarize_profile_rollups_for_baseline(items: list[ProfileRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_incident_baselines_from_rollup(items: list[ProfileRollup]) -> list[IncidentBaseline]:
    out: list[IncidentBaseline] = []
    for item in items:
        derived = new_incident_baseline(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_incident_baseline(item: IncidentBaseline) -> str:
    return profile_rollup_bucket(item.measured_value())
