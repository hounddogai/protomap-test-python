"""Fallback access request overrides: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackAccessRequestOverrideStatus(StrEnum):
    """Where a fallback access request override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackAccessRequestOverride:
    """One fallback access request override, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    name: str
    capacity: int
    status: FallbackAccessRequestOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestOverrideStatus) -> bool:
        match self.status:
            case FallbackAccessRequestOverrideStatus.OPEN:
                match next_:
                    case FallbackAccessRequestOverrideStatus.REOPENED:
                        return True
                return False
            case FallbackAccessRequestOverrideStatus.IN_REVIEW:
                match next_:
                    case FallbackAccessRequestOverrideStatus.ARCHIVED:
                        return True
                return False
            case FallbackAccessRequestOverrideStatus.RESOLVED:
                match next_:
                    case FallbackAccessRequestOverrideStatus.REOPENED | FallbackAccessRequestOverrideStatus.ARCHIVED:
                        return True
                return False
            case FallbackAccessRequestOverrideStatus.REOPENED:
                match next_:
                    case FallbackAccessRequestOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackAccessRequestOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'fallback access request override'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.capacity) + float(self.created_at), 2)

    def copy(self) -> FallbackAccessRequestOverride:
        return FallbackAccessRequestOverride(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            name=self.name,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_access_request_override(code: str, label: str) -> FallbackAccessRequestOverride:
    """Starts a fallback access request override in status open."""
    return FallbackAccessRequestOverride(
        code=code,
        label=label,
        created_at=0,
        name="",
        capacity=0,
        status=FallbackAccessRequestOverrideStatus.OPEN,
    )


class FallbackAccessRequestOverrideRule(Protocol):
    """A rule a fallback access request override must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestOverride) -> list[str]: ...


@dataclass
class FallbackAccessRequestOverrideCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAccessRequestOverride) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class FallbackAccessRequestOverrideCodePrefixRule:
    prefix: str

    def check(self, item: FallbackAccessRequestOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackAccessRequestOverrideNameLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestOverrideLabelLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestOverrideValidator:
    """Runs every rule of a fallback access request override."""

    rules: list[FallbackAccessRequestOverrideRule]

    def validate(self, item: FallbackAccessRequestOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAccessRequestOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_override_validator() -> FallbackAccessRequestOverrideValidator:
    return FallbackAccessRequestOverrideValidator(
        rules=[FallbackAccessRequestOverrideCreatedAtRangeRule(min=16, max=16), FallbackAccessRequestOverrideCodePrefixRule(prefix="OPS"), FallbackAccessRequestOverrideNameLengthRule(max_length=1000), FallbackAccessRequestOverrideLabelLengthRule(max_length=3600)],
    )


class FallbackAccessRequestOverrideStore(Protocol):
    """Keeps fallback access request overrides by code."""

    def find(self, code: str) -> FallbackAccessRequestOverride | None: ...

    def save(self, item: FallbackAccessRequestOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAccessRequestOverride]: ...


@dataclass
class MemoryFallbackAccessRequestOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAccessRequestOverride]
    order: list[str]

    def find(self, code: str) -> FallbackAccessRequestOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAccessRequestOverride) -> None:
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

    def list(self) -> list[FallbackAccessRequestOverride]:
        out: list[FallbackAccessRequestOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_access_request_override_store() -> FallbackAccessRequestOverrideStore:
    return MemoryFallbackAccessRequestOverrideStore(items={}, order=[])


@dataclass
class CachedFallbackAccessRequestOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAccessRequestOverrideStore
    entries: dict[str, FallbackAccessRequestOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAccessRequestOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAccessRequestOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAccessRequestOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAccessRequestOverride]:
        return self.inner.list()


def new_cached_fallback_access_request_override_store(
    inner: MemoryFallbackAccessRequestOverrideStore,
    ttl: int,
    clock: Clock,
) -> FallbackAccessRequestOverrideStore:
    return CachedFallbackAccessRequestOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAccessRequestOverrideQuery:
    """Selects fallback access request overrides. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAccessRequestOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAccessRequestOverride]) -> list[FallbackAccessRequestOverride]:
        matched: list[FallbackAccessRequestOverride] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_access_request_overrides(
    store: FallbackAccessRequestOverrideStore,
    query: FallbackAccessRequestOverrideQuery,
) -> list[FallbackAccessRequestOverride]:
    return query.apply(store.list())


@dataclass
class FallbackAccessRequestOverrideReport:
    """Totals of fallback access request overrides by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_access_request_override_report(
    title: str,
    items: list[FallbackAccessRequestOverride],
    clock: Clock,
) -> FallbackAccessRequestOverrideReport:
    groups: dict[str, list[FallbackAccessRequestOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackAccessRequestOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return FallbackAccessRequestOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackAccessRequestOverrideService:
    """Moves fallback access request overrides through their life cycle and keeps a journal of what it did."""

    store: FallbackAccessRequestOverrideStore
    validator: FallbackAccessRequestOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request override {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAccessRequestOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAccessRequestOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_access_request_override_service(
    store: FallbackAccessRequestOverrideStore,
    clock: Clock,
) -> FallbackAccessRequestOverrideService:
    return FallbackAccessRequestOverrideService(
        store=store,
        validator=default_fallback_access_request_override_validator(),
        clock=clock,
        journal=[],
    )


def classify_fallback_access_request_override(score: float) -> str:
    """Names the band a fallback access request override score falls in."""
    if score < 39.3:
        return "elevated"
    if score < 59.3:
        return "medium"
    if score < 87.5:
        return "critical"
    return "minimal"


def fallback_access_request_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def fallback_access_request_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73919.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73919.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_fallback_access_request_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
