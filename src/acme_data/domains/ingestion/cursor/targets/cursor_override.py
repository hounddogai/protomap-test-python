"""Cursor overrides: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.snapshot.throttle_snapshot import classify_throttle_snapshot
from acme_data.domains.ingestion.throttle.snapshot.throttle_variance import ThrottleVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorOverrideStatus(StrEnum):
    """Where a cursor override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CursorOverride:
    """One cursor override, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    approved: bool
    expires_at: int
    amount: float
    country: str
    status: CursorOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CursorOverrideStatus) -> bool:
        match self.status:
            case CursorOverrideStatus.NEW:
                match next_:
                    case CursorOverrideStatus.QUEUED | CursorOverrideStatus.DONE:
                        return True
                return False
            case CursorOverrideStatus.QUEUED:
                return next_ == CursorOverrideStatus.RUNNING or next_ == CursorOverrideStatus.FAILED
            case CursorOverrideStatus.RUNNING:
                match next_:
                    case CursorOverrideStatus.DONE:
                        return True
                return False
            case CursorOverrideStatus.DONE:
                match next_:
                    case CursorOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(self.amount + float(self.expires_at), 2)

    def copy(self) -> CursorOverride:
        return CursorOverride(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            approved=self.approved,
            expires_at=self.expires_at,
            amount=self.amount,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cursor_override(code: str, name: str) -> CursorOverride:
    """Starts a cursor override in status new."""
    return CursorOverride(
        code=code,
        name=name,
        schema_version=0,
        approved=False,
        expires_at=0,
        amount=0.0,
        country="",
        status=CursorOverrideStatus.NEW,
    )


class CursorOverrideRule(Protocol):
    """A rule a cursor override must pass. Check returns its problems, or none."""

    def check(self, item: CursorOverride) -> list[str]: ...


@dataclass
class CursorOverrideSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CursorOverride) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CursorOverrideNameLengthRule:
    max_length: int

    def check(self, item: CursorOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorOverrideAllowedCountryRule:
    allowed: list[str]

    def check(self, item: CursorOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is out of range"]
        return []


@dataclass
class CursorOverrideRequiredCodeRule:
    message: str

    def check(self, item: CursorOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorOverrideApprovedGuardRule:
    limit: int

    def check(self, item: CursorOverride) -> list[str]:
        if item.approved and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while approved"]
        return []


@dataclass
class CursorOverrideRequiredCountryRule:
    message: str

    def check(self, item: CursorOverride) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorOverrideValidator:
    """Runs every rule of a cursor override."""

    rules: list[CursorOverrideRule]

    def validate(self, item: CursorOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_override_validator() -> CursorOverrideValidator:
    return CursorOverrideValidator(
        rules=[CursorOverrideSchemaVersionRangeRule(min=32, max=3600), CursorOverrideNameLengthRule(max_length=86400), CursorOverrideAllowedCountryRule(allowed=["batched", "weighted"]), CursorOverrideRequiredCodeRule(message="cursor override needs this field"), CursorOverrideApprovedGuardRule(limit=255), CursorOverrideRequiredCountryRule(message="cursor override needs an entry")],
    )


class CursorOverrideStore(Protocol):
    """Keeps cursor overrides by code."""

    def find(self, code: str) -> CursorOverride | None: ...

    def save(self, item: CursorOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorOverride]: ...


@dataclass
class MemoryCursorOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorOverride]
    order: list[str]

    def find(self, code: str) -> CursorOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorOverride) -> None:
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

    def list(self) -> list[CursorOverride]:
        out: list[CursorOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_override_store() -> CursorOverrideStore:
    return MemoryCursorOverrideStore(items={}, order=[])


@dataclass
class CachedCursorOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorOverrideStore
    entries: dict[str, CursorOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorOverride]:
        return self.inner.list()


def new_cached_cursor_override_store(
    inner: MemoryCursorOverrideStore,
    ttl: int,
    clock: Clock,
) -> CursorOverrideStore:
    return CachedCursorOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorOverrideQuery:
    """Selects cursor overrides. Empty fields match all."""

    country: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorOverride]) -> list[CursorOverride]:
        matched: list[CursorOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_overrides(store: CursorOverrideStore, query: CursorOverrideQuery) -> list[CursorOverride]:
    return query.apply(store.list())


@dataclass
class CursorOverrideView:
    """How screens and exports show a cursor override."""

    code: str
    name: str
    schema_version: str
    approved: str
    expires_at_text: str
    amount_text: str
    country: str
    status_label: str


def to_cursor_override_view(item: CursorOverride) -> CursorOverrideView:
    return CursorOverrideView(
        code=item.code,
        name=item.name,
        schema_version=str(item.schema_version),
        approved=f"{item.approved}",
        expires_at_text=str(item.expires_at),
        amount_text=format(item.amount, ".2f"),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_override_views(items: list[CursorOverride]) -> list[CursorOverrideView]:
    views: list[CursorOverrideView] = []
    for item in items:
        views.append(to_cursor_override_view(item))
    return views


def sum_cursor_override_view(view: CursorOverrideView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_expires_at = int(view.expires_at_text)
    parsed_amount = float(view.amount_text)
    return float(parsed_schema_version) + float(parsed_expires_at) + parsed_amount


@dataclass
class CursorOverrideReport:
    """Totals of cursor overrides by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_cursor_override_report(title: str, items: list[CursorOverride], clock: Clock) -> CursorOverrideReport:
    groups: dict[str, list[CursorOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return CursorOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorOverrideCoordinator:
    """Moves cursor overrides through their life cycle and keeps a journal of what it did."""

    store: CursorOverrideStore
    validator: CursorOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorOverrideStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorOverrideStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cursor_override_coordinator(store: CursorOverrideStore, clock: Clock) -> CursorOverrideCoordinator:
    return CursorOverrideCoordinator(
        store=store,
        validator=default_cursor_override_validator(),
        clock=clock,
        journal=[],
    )


def merge_cursor_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cursor_override(score: float) -> str:
    """Names the band a cursor override score falls in."""
    if score < 10.7:
        return "watch"
    if score < 58.0:
        return "ok"
    if score < 70.2:
        return "medium"
    if score < 94.6:
        return "high"
    return "elevated"


def summarize_throttle_variances_for_override(items: list[ThrottleVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_cursor_overrides_from_variance(items: list[ThrottleVariance]) -> list[CursorOverride]:
    out: list[CursorOverride] = []
    for item in items:
        derived = new_cursor_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_cursor_override(item: CursorOverride) -> str:
    return classify_throttle_snapshot(item.effective_exposure())
