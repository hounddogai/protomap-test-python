"""Fallback tag policy mappings: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTagPolicyMappingStatus(StrEnum):
    """Where a fallback tag policy mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackTagPolicyMapping:
    """One fallback tag policy mapping, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    label: str
    expires_at: int
    active: bool
    status: FallbackTagPolicyMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTagPolicyMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackTagPolicyMappingStatus) -> bool:
        match self.status:
            case FallbackTagPolicyMappingStatus.PLANNED:
                return next_ == FallbackTagPolicyMappingStatus.COMPLETED
            case FallbackTagPolicyMappingStatus.SCHEDULED:
                match next_:
                    case FallbackTagPolicyMappingStatus.IN_PROGRESS | FallbackTagPolicyMappingStatus.COMPLETED:
                        return True
                return False
            case FallbackTagPolicyMappingStatus.IN_PROGRESS:
                match next_:
                    case FallbackTagPolicyMappingStatus.CANCELLED:
                        return True
                return False
            case FallbackTagPolicyMappingStatus.COMPLETED:
                match next_:
                    case FallbackTagPolicyMappingStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackTagPolicyMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback tag policy mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'fallback tag policy mapping'} {self.code}"

    def net_total(self) -> float:
        return round(self.budget - float(self.expires_at), 2)

    def copy(self) -> FallbackTagPolicyMapping:
        return FallbackTagPolicyMapping(
            code=self.code,
            title=self.title,
            budget=self.budget,
            label=self.label,
            expires_at=self.expires_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_tag_policy_mapping(code: str, title: str) -> FallbackTagPolicyMapping:
    """Starts a fallback tag policy mapping in status planned."""
    return FallbackTagPolicyMapping(
        code=code,
        title=title,
        budget=0.0,
        label="",
        expires_at=0,
        active=False,
        status=FallbackTagPolicyMappingStatus.PLANNED,
    )


class FallbackTagPolicyMappingRule(Protocol):
    """A rule a fallback tag policy mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackTagPolicyMapping) -> list[str]: ...


@dataclass
class FallbackTagPolicyMappingExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackTagPolicyMapping) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackTagPolicyMappingTitleLengthRule:
    max_length: int

    def check(self, item: FallbackTagPolicyMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTagPolicyMappingRequiredTitleRule:
    message: str

    def check(self, item: FallbackTagPolicyMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTagPolicyMappingValidator:
    """Runs every rule of a fallback tag policy mapping."""

    rules: list[FallbackTagPolicyMappingRule]

    def validate(self, item: FallbackTagPolicyMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackTagPolicyMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackTagPolicyMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_tag_policy_mapping_validator() -> FallbackTagPolicyMappingValidator:
    return FallbackTagPolicyMappingValidator(
        rules=[FallbackTagPolicyMappingExpiresAtRangeRule(min=1000, max=1000), FallbackTagPolicyMappingTitleLengthRule(max_length=120), FallbackTagPolicyMappingRequiredTitleRule(message="fallback tag policy mapping needs an entry")],
    )


class FallbackTagPolicyMappingStore(Protocol):
    """Keeps fallback tag policy mappings by code."""

    def find(self, code: str) -> FallbackTagPolicyMapping | None: ...

    def save(self, item: FallbackTagPolicyMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackTagPolicyMapping]: ...


@dataclass
class MemoryFallbackTagPolicyMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackTagPolicyMapping]
    order: list[str]

    def find(self, code: str) -> FallbackTagPolicyMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackTagPolicyMapping) -> None:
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

    def list(self) -> list[FallbackTagPolicyMapping]:
        out: list[FallbackTagPolicyMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_tag_policy_mapping_store() -> FallbackTagPolicyMappingStore:
    return MemoryFallbackTagPolicyMappingStore(items={}, order=[])


@dataclass
class CachedFallbackTagPolicyMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackTagPolicyMappingStore
    entries: dict[str, FallbackTagPolicyMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackTagPolicyMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackTagPolicyMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackTagPolicyMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackTagPolicyMapping]:
        return self.inner.list()


def new_cached_fallback_tag_policy_mapping_store(
    inner: MemoryFallbackTagPolicyMappingStore,
    ttl: int,
    clock: Clock,
) -> FallbackTagPolicyMappingStore:
    return CachedFallbackTagPolicyMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackTagPolicyMappingQuery:
    """Selects fallback tag policy mappings. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackTagPolicyMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackTagPolicyMapping]) -> list[FallbackTagPolicyMapping]:
        matched: list[FallbackTagPolicyMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_tag_policy_mappings(
    store: FallbackTagPolicyMappingStore,
    query: FallbackTagPolicyMappingQuery,
) -> list[FallbackTagPolicyMapping]:
    return query.apply(store.list())


@dataclass
class FallbackTagPolicyMappingView:
    """How screens and exports show a fallback tag policy mapping."""

    code_text: str
    title_text: str
    budget_text: str
    label: str
    expires_at_text: str
    active_text: str
    status_label: str


def to_fallback_tag_policy_mapping_view(item: FallbackTagPolicyMapping) -> FallbackTagPolicyMappingView:
    return FallbackTagPolicyMappingView(
        code_text=item.code,
        title_text=item.title,
        budget_text=format(item.budget, ".2f"),
        label=item.label,
        expires_at_text=str(item.expires_at),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_tag_policy_mapping_views(
    items: list[FallbackTagPolicyMapping],
) -> list[FallbackTagPolicyMappingView]:
    views: list[FallbackTagPolicyMappingView] = []
    for item in items:
        views.append(to_fallback_tag_policy_mapping_view(item))
    return views


def sum_fallback_tag_policy_mapping_view(view: FallbackTagPolicyMappingView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_budget + float(parsed_expires_at)


@dataclass
class FallbackTagPolicyMappingReport:
    """Totals of fallback tag policy mappings by title."""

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


def build_fallback_tag_policy_mapping_report(
    title: str,
    items: list[FallbackTagPolicyMapping],
    clock: Clock,
) -> FallbackTagPolicyMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackTagPolicyMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_tag_policy_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_fallback_tag_policy_mapping(score: float) -> str:
    """Names the band a fallback tag policy mapping score falls in."""
    if score < 15.7:
        return "high"
    if score < 68.0:
        return "elevated"
    if score < 77.4:
        return "ok"
    if score < 94.5:
        return "minimal"
    return "critical"


def probe_fallback_tag_policy_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-tag-policy-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_tag_policy_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
