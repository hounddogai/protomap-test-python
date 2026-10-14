"""Primary check run summaries: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.request.primary_check_run_request import PrimaryCheckRunRequest
from acme_data.domains.quality.check_run.request.primary_check_run_threshold import (
    primary_check_run_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryCheckRunSummaryStatus(StrEnum):
    """Where a primary check run summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryCheckRunSummary:
    """One primary check run summary, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    ends_at: int
    attributes: dict[str, str]
    cost: float
    timezone: str
    phone: str
    status: PrimaryCheckRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCheckRunSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCheckRunSummaryStatus) -> bool:
        match self.status:
            case PrimaryCheckRunSummaryStatus.OPEN:
                return next_ == PrimaryCheckRunSummaryStatus.IN_REVIEW or next_ == PrimaryCheckRunSummaryStatus.RESOLVED
            case PrimaryCheckRunSummaryStatus.IN_REVIEW:
                return next_ == PrimaryCheckRunSummaryStatus.RESOLVED
            case PrimaryCheckRunSummaryStatus.RESOLVED:
                return next_ == PrimaryCheckRunSummaryStatus.REOPENED or next_ == PrimaryCheckRunSummaryStatus.ARCHIVED
            case PrimaryCheckRunSummaryStatus.REOPENED:
                match next_:
                    case PrimaryCheckRunSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCheckRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary check run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary check run summary'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) - self.cost, 2)

    def copy(self) -> PrimaryCheckRunSummary:
        return PrimaryCheckRunSummary(
            code=self.code,
            label=self.label,
            active=self.active,
            ends_at=self.ends_at,
            attributes=self.attributes,
            cost=self.cost,
            timezone=self.timezone,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_check_run_summary(code: str, label: str) -> PrimaryCheckRunSummary:
    """Starts a primary check run summary in status open."""
    return PrimaryCheckRunSummary(
        code=code,
        label=label,
        active=False,
        ends_at=0,
        attributes={},
        cost=0.0,
        timezone="",
        phone="",
        status=PrimaryCheckRunSummaryStatus.OPEN,
    )


class PrimaryCheckRunSummaryRule(Protocol):
    """A rule a primary check run summary must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCheckRunSummary) -> list[str]: ...


@dataclass
class PrimaryCheckRunSummaryRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCheckRunSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunSummaryCostRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCheckRunSummary) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryCheckRunSummaryCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryCheckRunSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCheckRunSummaryRequiredLabelRule:
    message: str

    def check(self, item: PrimaryCheckRunSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunSummaryEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCheckRunSummary) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCheckRunSummaryActiveGuardRule:
    limit: int

    def check(self, item: PrimaryCheckRunSummary) -> list[str]:
        if item.active and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while active"]
        return []


@dataclass
class PrimaryCheckRunSummaryValidator:
    """Runs every rule of a primary check run summary."""

    rules: list[PrimaryCheckRunSummaryRule]

    def validate(self, item: PrimaryCheckRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCheckRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCheckRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_check_run_summary_validator() -> PrimaryCheckRunSummaryValidator:
    return PrimaryCheckRunSummaryValidator(
        rules=[PrimaryCheckRunSummaryRequiredCodeRule(message="primary check run summary needs an entry"), PrimaryCheckRunSummaryCostRangeRule(min=1.3, max=4778.5), PrimaryCheckRunSummaryCodeLengthRule(max_length=1000), PrimaryCheckRunSummaryRequiredLabelRule(message="primary check run summary needs this field"), PrimaryCheckRunSummaryEndsAtRangeRule(min=1000, max=86400), PrimaryCheckRunSummaryActiveGuardRule(limit=86400)],
    )


class PrimaryCheckRunSummaryStore(Protocol):
    """Keeps primary check run summaries by code."""

    def find(self, code: str) -> PrimaryCheckRunSummary | None: ...

    def save(self, item: PrimaryCheckRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCheckRunSummary]: ...


@dataclass
class MemoryPrimaryCheckRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCheckRunSummary]
    order: list[str]

    def find(self, code: str) -> PrimaryCheckRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCheckRunSummary) -> None:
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

    def list(self) -> list[PrimaryCheckRunSummary]:
        out: list[PrimaryCheckRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_check_run_summary_store() -> PrimaryCheckRunSummaryStore:
    return MemoryPrimaryCheckRunSummaryStore(items={}, order=[])


@dataclass
class CachedPrimaryCheckRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCheckRunSummaryStore
    entries: dict[str, PrimaryCheckRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCheckRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCheckRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCheckRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCheckRunSummary]:
        return self.inner.list()


def new_cached_primary_check_run_summary_store(
    inner: MemoryPrimaryCheckRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCheckRunSummaryStore:
    return CachedPrimaryCheckRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCheckRunSummaryQuery:
    """Selects primary check run summaries. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCheckRunSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCheckRunSummary]) -> list[PrimaryCheckRunSummary]:
        matched: list[PrimaryCheckRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_check_run_summaries(
    store: PrimaryCheckRunSummaryStore,
    query: PrimaryCheckRunSummaryQuery,
) -> list[PrimaryCheckRunSummary]:
    return query.apply(store.list())


@dataclass
class PrimaryCheckRunSummaryView:
    """How screens and exports show a primary check run summary."""

    code_text: str
    label: str
    active: str
    ends_at: str
    cost: str
    timezone: str
    phone: str
    status_label: str


def to_primary_check_run_summary_view(item: PrimaryCheckRunSummary) -> PrimaryCheckRunSummaryView:
    return PrimaryCheckRunSummaryView(
        code_text=item.code,
        label=item.label,
        active=f"{item.active}",
        ends_at=str(item.ends_at),
        cost=format(item.cost, ".2f"),
        timezone=item.timezone,
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_primary_check_run_summary_views(items: list[PrimaryCheckRunSummary]) -> list[PrimaryCheckRunSummaryView]:
    views: list[PrimaryCheckRunSummaryView] = []
    for item in items:
        views.append(to_primary_check_run_summary_view(item))
    return views


def sum_primary_check_run_summary_view(view: PrimaryCheckRunSummaryView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_cost = float(view.cost)
    return float(parsed_ends_at) + parsed_cost


def primary_check_run_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_check_run_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_primary_check_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-check-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_check_run_requests_for_summary(items: list[PrimaryCheckRunRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_primary_check_run_summaries_from_request(
    items: list[PrimaryCheckRunRequest],
) -> list[PrimaryCheckRunSummary]:
    out: list[PrimaryCheckRunSummary] = []
    for item in items:
        derived = new_primary_check_run_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_primary_check_run_summary(item: PrimaryCheckRunSummary) -> float:
    return primary_check_run_threshold_weight(1, True)
