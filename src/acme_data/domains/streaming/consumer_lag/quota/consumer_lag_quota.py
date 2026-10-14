"""Consumer lag quotas: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.rollup.rolling_replay_policy import (
    RollingReplayPolicy,
    rolling_replay_policy_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagQuotaStatus(StrEnum):
    """Where a consumer lag quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsumerLagQuota:
    """A consumer lag quota as the consumer lag team keeps it."""

    code: str
    name: str
    priority: int
    retries: int
    ratio: float
    pinned: bool
    category: str
    dataset_id: str
    status: ConsumerLagQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagQuotaStatus) -> bool:
        match self.status:
            case ConsumerLagQuotaStatus.PROPOSED:
                return next_ == ConsumerLagQuotaStatus.WITHDRAWN
            case ConsumerLagQuotaStatus.APPROVED:
                match next_:
                    case ConsumerLagQuotaStatus.REJECTED:
                        return True
                return False
            case ConsumerLagQuotaStatus.REJECTED:
                return next_ == ConsumerLagQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: ConsumerLagQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.priority) * self.ratio, 2)

    def copy(self) -> ConsumerLagQuota:
        return ConsumerLagQuota(
            code=self.code,
            name=self.name,
            priority=self.priority,
            retries=self.retries,
            ratio=self.ratio,
            pinned=self.pinned,
            category=self.category,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consumer_lag_quota(code: str, name: str) -> ConsumerLagQuota:
    """Starts a consumer lag quota in status proposed."""
    return ConsumerLagQuota(
        code=code,
        name=name,
        priority=0,
        retries=0,
        ratio=0.0,
        pinned=False,
        category="",
        dataset_id="",
        status=ConsumerLagQuotaStatus.PROPOSED,
    )


class ConsumerLagQuotaRule(Protocol):
    """A rule a consumer lag quota must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagQuota) -> list[str]: ...


@dataclass
class ConsumerLagQuotaDatasetIdLengthRule:
    max_length: int

    def check(self, item: ConsumerLagQuota) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagQuotaRequiredNameRule:
    message: str

    def check(self, item: ConsumerLagQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagQuotaPinnedGuardRule:
    limit: int

    def check(self, item: ConsumerLagQuota) -> list[str]:
        if item.pinned and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ConsumerLagQuotaValidator:
    """Runs every rule of a consumer lag quota."""

    rules: list[ConsumerLagQuotaRule]

    def validate(self, item: ConsumerLagQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_quota_validator() -> ConsumerLagQuotaValidator:
    return ConsumerLagQuotaValidator(
        rules=[ConsumerLagQuotaDatasetIdLengthRule(max_length=255), ConsumerLagQuotaRequiredNameRule(message="consumer lag quota needs this field"), ConsumerLagQuotaPinnedGuardRule(limit=32)],
    )


class ConsumerLagQuotaStore(Protocol):
    """Keeps consumer lag quotas by code."""

    def find(self, code: str) -> ConsumerLagQuota | None: ...

    def save(self, item: ConsumerLagQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagQuota]: ...


@dataclass
class MemoryConsumerLagQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagQuota]
    order: list[str]

    def find(self, code: str) -> ConsumerLagQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagQuota) -> None:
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

    def list(self) -> list[ConsumerLagQuota]:
        out: list[ConsumerLagQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_quota_store() -> ConsumerLagQuotaStore:
    return MemoryConsumerLagQuotaStore(items={}, order=[])


@dataclass
class CachedConsumerLagQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagQuotaStore
    entries: dict[str, ConsumerLagQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagQuota]:
        return self.inner.list()


def new_cached_consumer_lag_quota_store(
    inner: MemoryConsumerLagQuotaStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagQuotaStore:
    return CachedConsumerLagQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagQuotaQuery:
    """Selects consumer lag quotas. Empty fields match all."""

    category: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagQuota) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagQuota]) -> list[ConsumerLagQuota]:
        matched: list[ConsumerLagQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_quotas(store: ConsumerLagQuotaStore, query: ConsumerLagQuotaQuery) -> list[ConsumerLagQuota]:
    return query.apply(store.list())


@dataclass
class ConsumerLagQuotaView:
    """How screens and exports show a consumer lag quota."""

    code: str
    name: str
    priority: str
    retries: str
    ratio: str
    pinned_text: str
    category: str
    dataset_id: str
    status_label: str


def to_consumer_lag_quota_view(item: ConsumerLagQuota) -> ConsumerLagQuotaView:
    return ConsumerLagQuotaView(
        code=item.code,
        name=item.name,
        priority=str(item.priority),
        retries=str(item.retries),
        ratio=format(item.ratio, ".2f"),
        pinned_text=f"{item.pinned}",
        category=item.category,
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_quota_views(items: list[ConsumerLagQuota]) -> list[ConsumerLagQuotaView]:
    views: list[ConsumerLagQuotaView] = []
    for item in items:
        views.append(to_consumer_lag_quota_view(item))
    return views


def sum_consumer_lag_quota_view(view: ConsumerLagQuotaView) -> float:
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries)
    parsed_ratio = float(view.ratio)
    return float(parsed_priority) + float(parsed_retries) + parsed_ratio


@dataclass
class ConsumerLagQuotaReport:
    """Totals of consumer lag quotas by category."""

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


def build_consumer_lag_quota_report(
    title: str,
    items: list[ConsumerLagQuota],
    clock: Clock,
) -> ConsumerLagQuotaReport:
    groups: dict[str, list[ConsumerLagQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ConsumerLagQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consumer_lag_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_rolling_replay_policies_for_quota(items: list[RollingReplayPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_consumer_lag_quotas_from_policy(items: list[RollingReplayPolicy]) -> list[ConsumerLagQuota]:
    out: list[ConsumerLagQuota] = []
    for item in items:
        derived = new_consumer_lag_quota(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_consumer_lag_quota(item: ConsumerLagQuota) -> float:
    return rolling_replay_policy_weight(4, True)
