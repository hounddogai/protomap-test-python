"""Quarantine profiles: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.window.expectation_allocation import (
    ExpectationAllocation,
    expectation_allocation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineProfileStatus(StrEnum):
    """Where a quarantine profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QuarantineProfile:
    """The record of a quarantine profile and its current status."""

    code: str
    title: str
    amount: float
    created_at: int
    limit: int
    margin: float
    updated_at: int
    null_ratio: float
    status: QuarantineProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QuarantineProfileStatus) -> bool:
        match self.status:
            case QuarantineProfileStatus.IDLE:
                match next_:
                    case QuarantineProfileStatus.STOPPED:
                        return True
                return False
            case QuarantineProfileStatus.WARMING:
                match next_:
                    case QuarantineProfileStatus.DRAINING:
                        return True
                return False
            case QuarantineProfileStatus.READY:
                match next_:
                    case QuarantineProfileStatus.STOPPED:
                        return True
                return False
            case QuarantineProfileStatus.DRAINING:
                return next_ == QuarantineProfileStatus.STOPPED
        return False

    def move_to(self, next_: QuarantineProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(float(self.limit) * self.amount, 2)

    def copy(self) -> QuarantineProfile:
        return QuarantineProfile(
            code=self.code,
            title=self.title,
            amount=self.amount,
            created_at=self.created_at,
            limit=self.limit,
            margin=self.margin,
            updated_at=self.updated_at,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_profile(code: str, title: str) -> QuarantineProfile:
    """Starts a quarantine profile in status idle."""
    return QuarantineProfile(
        code=code,
        title=title,
        amount=0.0,
        created_at=0,
        limit=0,
        margin=0.0,
        updated_at=0,
        null_ratio=0.0,
        status=QuarantineProfileStatus.IDLE,
    )


class QuarantineProfileRule(Protocol):
    """A rule a quarantine profile must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineProfile) -> list[str]: ...


@dataclass
class QuarantineProfileTitleLengthRule:
    max_length: int

    def check(self, item: QuarantineProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineProfileRequiredCodeRule:
    message: str

    def check(self, item: QuarantineProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineProfileCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineProfileAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QuarantineProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class QuarantineProfileValidator:
    """Runs every rule of a quarantine profile."""

    rules: list[QuarantineProfileRule]

    def validate(self, item: QuarantineProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_profile_validator() -> QuarantineProfileValidator:
    return QuarantineProfileValidator(
        rules=[QuarantineProfileTitleLengthRule(max_length=86400), QuarantineProfileRequiredCodeRule(message="quarantine profile needs this field"), QuarantineProfileCodeLengthRule(max_length=16), QuarantineProfileAllowedTitleRule(allowed=[])],
    )


class QuarantineProfileStore(Protocol):
    """Keeps quarantine profiles by code."""

    def find(self, code: str) -> QuarantineProfile | None: ...

    def save(self, item: QuarantineProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineProfile]: ...


@dataclass
class MemoryQuarantineProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineProfile]
    order: list[str]

    def find(self, code: str) -> QuarantineProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineProfile) -> None:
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

    def list(self) -> list[QuarantineProfile]:
        out: list[QuarantineProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_profile_store() -> QuarantineProfileStore:
    return MemoryQuarantineProfileStore(items={}, order=[])


@dataclass
class CachedQuarantineProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineProfileStore
    entries: dict[str, QuarantineProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineProfile]:
        return self.inner.list()


def new_cached_quarantine_profile_store(
    inner: MemoryQuarantineProfileStore,
    ttl: int,
    clock: Clock,
) -> QuarantineProfileStore:
    return CachedQuarantineProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineProfileQuery:
    """Selects quarantine profiles. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineProfile]) -> list[QuarantineProfile]:
        matched: list[QuarantineProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_profiles(
    store: QuarantineProfileStore,
    query: QuarantineProfileQuery,
) -> list[QuarantineProfile]:
    return query.apply(store.list())


@dataclass
class QuarantineProfileView:
    """How screens and exports show a quarantine profile."""

    code: str
    title: str
    amount_text: str
    created_at: str
    limit: str
    margin: str
    updated_at_text: str
    null_ratio: str
    status_label: str


def to_quarantine_profile_view(item: QuarantineProfile) -> QuarantineProfileView:
    return QuarantineProfileView(
        code=truncate(item.code, 120),
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        created_at=str(item.created_at),
        limit=str(item.limit),
        margin=format(item.margin, ".2f"),
        updated_at_text=str(item.updated_at),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_profile_views(items: list[QuarantineProfile]) -> list[QuarantineProfileView]:
    views: list[QuarantineProfileView] = []
    for item in items:
        views.append(to_quarantine_profile_view(item))
    return views


def sum_quarantine_profile_view(view: QuarantineProfileView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_created_at = int(view.created_at)
    parsed_limit = int(view.limit)
    return parsed_amount + float(parsed_created_at) + float(parsed_limit)


@dataclass
class QuarantineProfileReport:
    """Totals of quarantine profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_quarantine_profile_report(
    title: str,
    items: list[QuarantineProfile],
    clock: Clock,
) -> QuarantineProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineProfileService:
    """Moves quarantine profiles through their life cycle and keeps a journal of what it did."""

    store: QuarantineProfileStore
    validator: QuarantineProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_quarantine_profile_service(store: QuarantineProfileStore, clock: Clock) -> QuarantineProfileService:
    return QuarantineProfileService(
        store=store,
        validator=default_quarantine_profile_validator(),
        clock=clock,
        journal=[],
    )


def normalize_quarantine_profile_code(code: str) -> str:
    """Puts a quarantine profile code in its canonical QP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QP-"):
        return clean
    return f"QP-{clean.replace(' ', '-')}"


def quarantine_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def quarantine_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54298.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54298.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_quarantine_profile(score: float) -> str:
    """Names the band a quarantine profile score falls in."""
    if score < 11.2:
        return "ok"
    if score < 24.4:
        return "elevated"
    return "medium"


def summarize_expectation_allocations_for_profile(items: list[ExpectationAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_quarantine_profiles_from_allocation(items: list[ExpectationAllocation]) -> list[QuarantineProfile]:
    out: list[QuarantineProfile] = []
    for item in items:
        derived = new_quarantine_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_quarantine_profile(item: QuarantineProfile) -> str:
    return expectation_allocation_bucket(item.net_exposure())
