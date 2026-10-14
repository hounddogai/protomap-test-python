"""Pending access request checkpoints: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.weighted_request_milestone.pending_access_request_milestone import (
    PendingAccessRequestMilestone,
)
from acme_data.domains.governance.access_request.weighted_request_milestone.primary_access_request_policy import (
    normalize_primary_access_request_policy_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingAccessRequestCheckpointStatus(StrEnum):
    """Where a pending access request checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingAccessRequestCheckpoint:
    """A pending access request checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    weight: float
    rate: float
    category: str
    status: PendingAccessRequestCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAccessRequestCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingAccessRequestCheckpointStatus) -> bool:
        match self.status:
            case PendingAccessRequestCheckpointStatus.OPEN:
                return next_ == PendingAccessRequestCheckpointStatus.IN_REVIEW or next_ == PendingAccessRequestCheckpointStatus.RESOLVED
            case PendingAccessRequestCheckpointStatus.IN_REVIEW:
                match next_:
                    case PendingAccessRequestCheckpointStatus.REOPENED | PendingAccessRequestCheckpointStatus.ARCHIVED:
                        return True
                return False
            case PendingAccessRequestCheckpointStatus.RESOLVED:
                return next_ == PendingAccessRequestCheckpointStatus.ARCHIVED
            case PendingAccessRequestCheckpointStatus.REOPENED:
                match next_:
                    case PendingAccessRequestCheckpointStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAccessRequestCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending access request checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending access request checkpoint'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.rate - self.weight, 2)

    def copy(self) -> PendingAccessRequestCheckpoint:
        return PendingAccessRequestCheckpoint(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            weight=self.weight,
            rate=self.rate,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_access_request_checkpoint(code: str, name: str) -> PendingAccessRequestCheckpoint:
    """Starts a pending access request checkpoint in status open."""
    return PendingAccessRequestCheckpoint(
        code=code,
        name=name,
        feature_name="",
        weight=0.0,
        rate=0.0,
        category="",
        status=PendingAccessRequestCheckpointStatus.OPEN,
    )


class PendingAccessRequestCheckpointRule(Protocol):
    """A rule a pending access request checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PendingAccessRequestCheckpoint) -> list[str]: ...


@dataclass
class PendingAccessRequestCheckpointRequiredCategoryRule:
    message: str

    def check(self, item: PendingAccessRequestCheckpoint) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAccessRequestCheckpointAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: PendingAccessRequestCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is blocked"]
        return []


@dataclass
class PendingAccessRequestCheckpointRequiredNameRule:
    message: str

    def check(self, item: PendingAccessRequestCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAccessRequestCheckpointRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingAccessRequestCheckpoint) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingAccessRequestCheckpointCategoryLengthRule:
    max_length: int

    def check(self, item: PendingAccessRequestCheckpoint) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAccessRequestCheckpointFeatureNameLengthRule:
    max_length: int

    def check(self, item: PendingAccessRequestCheckpoint) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAccessRequestCheckpointValidator:
    """Runs every rule of a pending access request checkpoint."""

    rules: list[PendingAccessRequestCheckpointRule]

    def validate(self, item: PendingAccessRequestCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAccessRequestCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAccessRequestCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_access_request_checkpoint_validator() -> PendingAccessRequestCheckpointValidator:
    return PendingAccessRequestCheckpointValidator(
        rules=[PendingAccessRequestCheckpointRequiredCategoryRule(message="pending access request checkpoint needs this field"), PendingAccessRequestCheckpointAllowedFeatureNameRule(allowed=[]), PendingAccessRequestCheckpointRequiredNameRule(message="pending access request checkpoint needs this field"), PendingAccessRequestCheckpointRateRangeRule(min=6.7, max=1627.7), PendingAccessRequestCheckpointCategoryLengthRule(max_length=120), PendingAccessRequestCheckpointFeatureNameLengthRule(max_length=80)],
    )


class PendingAccessRequestCheckpointStore(Protocol):
    """Keeps pending access request checkpoints by code."""

    def find(self, code: str) -> PendingAccessRequestCheckpoint | None: ...

    def save(self, item: PendingAccessRequestCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAccessRequestCheckpoint]: ...


@dataclass
class MemoryPendingAccessRequestCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAccessRequestCheckpoint]
    order: list[str]

    def find(self, code: str) -> PendingAccessRequestCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAccessRequestCheckpoint) -> None:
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

    def list(self) -> list[PendingAccessRequestCheckpoint]:
        out: list[PendingAccessRequestCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_access_request_checkpoint_store() -> PendingAccessRequestCheckpointStore:
    return MemoryPendingAccessRequestCheckpointStore(items={}, order=[])


@dataclass
class CachedPendingAccessRequestCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAccessRequestCheckpointStore
    entries: dict[str, PendingAccessRequestCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAccessRequestCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAccessRequestCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAccessRequestCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAccessRequestCheckpoint]:
        return self.inner.list()


def new_cached_pending_access_request_checkpoint_store(
    inner: MemoryPendingAccessRequestCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PendingAccessRequestCheckpointStore:
    return CachedPendingAccessRequestCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAccessRequestCheckpointQuery:
    """Selects pending access request checkpoints. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAccessRequestCheckpoint) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAccessRequestCheckpoint]) -> list[PendingAccessRequestCheckpoint]:
        matched: list[PendingAccessRequestCheckpoint] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_access_request_checkpoints(
    store: PendingAccessRequestCheckpointStore,
    query: PendingAccessRequestCheckpointQuery,
) -> list[PendingAccessRequestCheckpoint]:
    return query.apply(store.list())


@dataclass
class PendingAccessRequestCheckpointView:
    """How screens and exports show a pending access request checkpoint."""

    code: str
    name: str
    feature_name_text: str
    weight: str
    rate_text: str
    category: str
    status_label: str


def to_pending_access_request_checkpoint_view(
    item: PendingAccessRequestCheckpoint,
) -> PendingAccessRequestCheckpointView:
    return PendingAccessRequestCheckpointView(
        code=item.code,
        name=item.name,
        feature_name_text=item.feature_name,
        weight=format(item.weight, ".2f"),
        rate_text=format(item.rate, ".2f"),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_pending_access_request_checkpoint_views(
    items: list[PendingAccessRequestCheckpoint],
) -> list[PendingAccessRequestCheckpointView]:
    views: list[PendingAccessRequestCheckpointView] = []
    for item in items:
        views.append(to_pending_access_request_checkpoint_view(item))
    return views


def sum_pending_access_request_checkpoint_view(view: PendingAccessRequestCheckpointView) -> float:
    parsed_weight = float(view.weight)
    parsed_rate = float(view.rate_text)
    return parsed_weight + parsed_rate


@dataclass
class PendingAccessRequestCheckpointReport:
    """Totals of pending access request checkpoints by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_pending_access_request_checkpoint_report(
    title: str,
    items: list[PendingAccessRequestCheckpoint],
    clock: Clock,
) -> PendingAccessRequestCheckpointReport:
    groups: dict[str, list[PendingAccessRequestCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingAccessRequestCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return PendingAccessRequestCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_access_request_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_access_request_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-access-request-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_access_request_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_pending_access_request_milestones_for_checkpoint(
    items: list[PendingAccessRequestMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_pending_access_request_checkpoints_from_milestone(
    items: list[PendingAccessRequestMilestone],
) -> list[PendingAccessRequestCheckpoint]:
    out: list[PendingAccessRequestCheckpoint] = []
    for item in items:
        derived = new_pending_access_request_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_pending_access_request_checkpoint(item: PendingAccessRequestCheckpoint) -> str:
    return normalize_primary_access_request_policy_code(item.code)
