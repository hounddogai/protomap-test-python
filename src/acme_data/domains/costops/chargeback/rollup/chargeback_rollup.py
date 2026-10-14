"""Chargeback rollups: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.quota.chargeback_manifest import classify_chargeback_manifest
from acme_data.domains.costops.chargeback.quota.chargeback_quota import ChargebackQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackRollupStatus(StrEnum):
    """Where a chargeback rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ChargebackRollup:
    """The record of a chargeback rollup and its current status."""

    code: str
    title: str
    created_at: int
    label: str
    revision: int
    status: ChargebackRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ChargebackRollupStatus) -> bool:
        match self.status:
            case ChargebackRollupStatus.DRAFT:
                match next_:
                    case ChargebackRollupStatus.ACTIVE:
                        return True
                return False
            case ChargebackRollupStatus.PENDING:
                return next_ == ChargebackRollupStatus.SUSPENDED
            case ChargebackRollupStatus.ACTIVE:
                return next_ == ChargebackRollupStatus.SUSPENDED or next_ == ChargebackRollupStatus.CLOSED
            case ChargebackRollupStatus.SUSPENDED:
                return next_ == ChargebackRollupStatus.CLOSED
        return False

    def move_to(self, next_: ChargebackRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'chargeback rollup'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.revision) - float(self.created_at), 2)

    def copy(self) -> ChargebackRollup:
        return ChargebackRollup(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            label=self.label,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_chargeback_rollup(code: str, title: str) -> ChargebackRollup:
    """Starts a chargeback rollup in status draft."""
    return ChargebackRollup(
        code=code,
        title=title,
        created_at=0,
        label="",
        revision=0,
        status=ChargebackRollupStatus.DRAFT,
    )


class ChargebackRollupRule(Protocol):
    """A rule a chargeback rollup must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackRollup) -> list[str]: ...


@dataclass
class ChargebackRollupTitleLengthRule:
    max_length: int

    def check(self, item: ChargebackRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackRollupRequiredTitleRule:
    message: str

    def check(self, item: ChargebackRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackRollupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ChargebackRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class ChargebackRollupValidator:
    """Runs every rule of a chargeback rollup."""

    rules: list[ChargebackRollupRule]

    def validate(self, item: ChargebackRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_rollup_validator() -> ChargebackRollupValidator:
    return ChargebackRollupValidator(
        rules=[ChargebackRollupTitleLengthRule(max_length=3600), ChargebackRollupRequiredTitleRule(message="chargeback rollup needs this field"), ChargebackRollupAllowedTitleRule(allowed=["weighted", "adaptive"])],
    )


class ChargebackRollupStore(Protocol):
    """Keeps chargeback rollups by code."""

    def find(self, code: str) -> ChargebackRollup | None: ...

    def save(self, item: ChargebackRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackRollup]: ...


@dataclass
class MemoryChargebackRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackRollup]
    order: list[str]

    def find(self, code: str) -> ChargebackRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackRollup) -> None:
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

    def list(self) -> list[ChargebackRollup]:
        out: list[ChargebackRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_rollup_store() -> ChargebackRollupStore:
    return MemoryChargebackRollupStore(items={}, order=[])


@dataclass
class CachedChargebackRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackRollupStore
    entries: dict[str, ChargebackRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackRollup]:
        return self.inner.list()


def new_cached_chargeback_rollup_store(
    inner: MemoryChargebackRollupStore,
    ttl: int,
    clock: Clock,
) -> ChargebackRollupStore:
    return CachedChargebackRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackRollupQuery:
    """Selects chargeback rollups. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackRollup]) -> list[ChargebackRollup]:
        matched: list[ChargebackRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_rollups(store: ChargebackRollupStore, query: ChargebackRollupQuery) -> list[ChargebackRollup]:
    return query.apply(store.list())


@dataclass
class ChargebackRollupView:
    """How screens and exports show a chargeback rollup."""

    code_text: str
    title: str
    created_at: str
    label_text: str
    revision: str
    status_label: str


def to_chargeback_rollup_view(item: ChargebackRollup) -> ChargebackRollupView:
    return ChargebackRollupView(
        code_text=item.code,
        title=item.title,
        created_at=str(item.created_at),
        label_text=item.label,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_rollup_views(items: list[ChargebackRollup]) -> list[ChargebackRollupView]:
    views: list[ChargebackRollupView] = []
    for item in items:
        views.append(to_chargeback_rollup_view(item))
    return views


def sum_chargeback_rollup_view(view: ChargebackRollupView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_revision = int(view.revision)
    return float(parsed_created_at) + float(parsed_revision)


@dataclass
class ChargebackRollupReport:
    """Totals of chargeback rollups by title."""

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


def build_chargeback_rollup_report(
    title: str,
    items: list[ChargebackRollup],
    clock: Clock,
) -> ChargebackRollupReport:
    groups: dict[str, list[ChargebackRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ChargebackRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackRollupDesk:
    """Moves chargeback rollups through their life cycle and keeps a journal of what it did."""

    store: ChargebackRollupStore
    validator: ChargebackRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_chargeback_rollup_desk(store: ChargebackRollupStore, clock: Clock) -> ChargebackRollupDesk:
    return ChargebackRollupDesk(
        store=store,
        validator=default_chargeback_rollup_validator(),
        clock=clock,
        journal=[],
    )


def classify_chargeback_rollup(score: float) -> str:
    """Names the band a chargeback rollup score falls in."""
    if score < 9.1:
        return "minimal"
    if score < 31.2:
        return "medium"
    if score < 53.2:
        return "low"
    return "watch"


def chargeback_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71351.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71351.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_chargeback_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_chargeback_quotas_for_rollup(items: list[ChargebackQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_chargeback_rollups_from_quota(items: list[ChargebackQuota]) -> list[ChargebackRollup]:
    out: list[ChargebackRollup] = []
    for item in items:
        derived = new_chargeback_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_chargeback_rollup(item: ChargebackRollup) -> str:
    return classify_chargeback_manifest(item.effective_load())
