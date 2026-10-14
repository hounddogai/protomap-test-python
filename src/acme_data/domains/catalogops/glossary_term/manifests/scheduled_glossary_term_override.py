"""Scheduled glossary term overrides: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.claim.batched_steward_claim import BatchedStewardClaim
from acme_data.domains.catalogops.steward.claim.weighted_steward_proposal import classify_weighted_steward_proposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledGlossaryTermOverrideStatus(StrEnum):
    """Where a scheduled glossary term override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledGlossaryTermOverride:
    """A scheduled glossary term override. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    rate: float
    limit: int
    expires_at: int
    status: ScheduledGlossaryTermOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledGlossaryTermOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledGlossaryTermOverrideStatus) -> bool:
        match self.status:
            case ScheduledGlossaryTermOverrideStatus.PLANNED:
                match next_:
                    case ScheduledGlossaryTermOverrideStatus.SCHEDULED | ScheduledGlossaryTermOverrideStatus.IN_PROGRESS:
                        return True
                return False
            case ScheduledGlossaryTermOverrideStatus.SCHEDULED:
                return next_ == ScheduledGlossaryTermOverrideStatus.IN_PROGRESS
            case ScheduledGlossaryTermOverrideStatus.IN_PROGRESS:
                return next_ == ScheduledGlossaryTermOverrideStatus.CANCELLED
            case ScheduledGlossaryTermOverrideStatus.COMPLETED:
                return next_ == ScheduledGlossaryTermOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledGlossaryTermOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled glossary term override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.rate - float(self.limit), 2)

    def copy(self) -> ScheduledGlossaryTermOverride:
        return ScheduledGlossaryTermOverride(
            code=self.code,
            title=self.title,
            discount=self.discount,
            rate=self.rate,
            limit=self.limit,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_glossary_term_override(code: str, title: str) -> ScheduledGlossaryTermOverride:
    """Starts a scheduled glossary term override in status planned."""
    return ScheduledGlossaryTermOverride(
        code=code,
        title=title,
        discount=0.0,
        rate=0.0,
        limit=0,
        expires_at=0,
        status=ScheduledGlossaryTermOverrideStatus.PLANNED,
    )


class ScheduledGlossaryTermOverrideRule(Protocol):
    """A rule a scheduled glossary term override must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledGlossaryTermOverride) -> list[str]: ...


@dataclass
class ScheduledGlossaryTermOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledGlossaryTermOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ScheduledGlossaryTermOverrideTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledGlossaryTermOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGlossaryTermOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledGlossaryTermOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGlossaryTermOverrideValidator:
    """Runs every rule of a scheduled glossary term override."""

    rules: list[ScheduledGlossaryTermOverrideRule]

    def validate(self, item: ScheduledGlossaryTermOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledGlossaryTermOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledGlossaryTermOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_glossary_term_override_validator() -> ScheduledGlossaryTermOverrideValidator:
    return ScheduledGlossaryTermOverrideValidator(
        rules=[ScheduledGlossaryTermOverrideAllowedCodeRule(allowed=["tiered", "capped", "strict"]), ScheduledGlossaryTermOverrideTitleLengthRule(max_length=120), ScheduledGlossaryTermOverrideCodeLengthRule(max_length=120)],
    )


class ScheduledGlossaryTermOverrideStore(Protocol):
    """Keeps scheduled glossary term overrides by code."""

    def find(self, code: str) -> ScheduledGlossaryTermOverride | None: ...

    def save(self, item: ScheduledGlossaryTermOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledGlossaryTermOverride]: ...


@dataclass
class MemoryScheduledGlossaryTermOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledGlossaryTermOverride]
    order: list[str]

    def find(self, code: str) -> ScheduledGlossaryTermOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledGlossaryTermOverride) -> None:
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

    def list(self) -> list[ScheduledGlossaryTermOverride]:
        out: list[ScheduledGlossaryTermOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_glossary_term_override_store() -> ScheduledGlossaryTermOverrideStore:
    return MemoryScheduledGlossaryTermOverrideStore(items={}, order=[])


@dataclass
class CachedScheduledGlossaryTermOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledGlossaryTermOverrideStore
    entries: dict[str, ScheduledGlossaryTermOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledGlossaryTermOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledGlossaryTermOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledGlossaryTermOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledGlossaryTermOverride]:
        return self.inner.list()


def new_cached_scheduled_glossary_term_override_store(
    inner: MemoryScheduledGlossaryTermOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduledGlossaryTermOverrideStore:
    return CachedScheduledGlossaryTermOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledGlossaryTermOverrideQuery:
    """Selects scheduled glossary term overrides. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledGlossaryTermOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledGlossaryTermOverride]) -> list[ScheduledGlossaryTermOverride]:
        matched: list[ScheduledGlossaryTermOverride] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_glossary_term_overrides(
    store: ScheduledGlossaryTermOverrideStore,
    query: ScheduledGlossaryTermOverrideQuery,
) -> list[ScheduledGlossaryTermOverride]:
    return query.apply(store.list())


@dataclass
class ScheduledGlossaryTermOverrideView:
    """How screens and exports show a scheduled glossary term override."""

    code_text: str
    title: str
    discount_text: str
    rate: str
    limit: str
    expires_at: str
    status_label: str


def to_scheduled_glossary_term_override_view(
    item: ScheduledGlossaryTermOverride,
) -> ScheduledGlossaryTermOverrideView:
    return ScheduledGlossaryTermOverrideView(
        code_text=item.code,
        title=item.title,
        discount_text=format(item.discount, ".2f"),
        rate=format(item.rate, ".2f"),
        limit=str(item.limit),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_glossary_term_override_views(
    items: list[ScheduledGlossaryTermOverride],
) -> list[ScheduledGlossaryTermOverrideView]:
    views: list[ScheduledGlossaryTermOverrideView] = []
    for item in items:
        views.append(to_scheduled_glossary_term_override_view(item))
    return views


def sum_scheduled_glossary_term_override_view(view: ScheduledGlossaryTermOverrideView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_rate = float(view.rate)
    parsed_limit = int(view.limit)
    return parsed_discount + parsed_rate + float(parsed_limit)


@dataclass
class ScheduledGlossaryTermOverrideReport:
    """Totals of scheduled glossary term overrides by title."""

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


def build_scheduled_glossary_term_override_report(
    title: str,
    items: list[ScheduledGlossaryTermOverride],
    clock: Clock,
) -> ScheduledGlossaryTermOverrideReport:
    groups: dict[str, list[ScheduledGlossaryTermOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledGlossaryTermOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ScheduledGlossaryTermOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_glossary_term_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_glossary_term_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19459.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19459.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_glossary_term_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_glossary_term_override(score: float) -> str:
    """Names the band a scheduled glossary term override score falls in."""
    if score < 4.9:
        return "ok"
    if score < 21.3:
        return "minimal"
    if score < 84.1:
        return "medium"
    return "critical"


def summarize_batched_steward_claims_for_override(items: list[BatchedStewardClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_scheduled_glossary_term_overrides_from_claim(
    items: list[BatchedStewardClaim],
) -> list[ScheduledGlossaryTermOverride]:
    out: list[ScheduledGlossaryTermOverride] = []
    for item in items:
        derived = new_scheduled_glossary_term_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_scheduled_glossary_term_override(item: ScheduledGlossaryTermOverride) -> str:
    return classify_weighted_steward_proposal(item.effective_volume())
