"""Weighted schedule quotas: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.targets.capped_cell_run_rollup import classify_capped_cell_run_rollup
from acme_data.domains.notebooks.cell_run.targets.capped_cell_run_target import CappedCellRunTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedScheduleQuotaStatus(StrEnum):
    """Where a weighted schedule quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedScheduleQuota:
    """A weighted schedule quota as the schedule team keeps it."""

    code: str
    label: str
    floor_value: float
    external_ref: str
    batch_size: int
    channel: str
    sequence: int
    status: WeightedScheduleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedScheduleQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedScheduleQuotaStatus) -> bool:
        match self.status:
            case WeightedScheduleQuotaStatus.OPEN:
                return next_ == WeightedScheduleQuotaStatus.REOPENED or next_ == WeightedScheduleQuotaStatus.ARCHIVED
            case WeightedScheduleQuotaStatus.IN_REVIEW:
                match next_:
                    case WeightedScheduleQuotaStatus.RESOLVED | WeightedScheduleQuotaStatus.ARCHIVED:
                        return True
                return False
            case WeightedScheduleQuotaStatus.RESOLVED:
                return next_ == WeightedScheduleQuotaStatus.REOPENED or next_ == WeightedScheduleQuotaStatus.ARCHIVED
            case WeightedScheduleQuotaStatus.REOPENED:
                match next_:
                    case WeightedScheduleQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedScheduleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schedule quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.batch_size) - self.floor_value, 2)

    def copy(self) -> WeightedScheduleQuota:
        return WeightedScheduleQuota(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            channel=self.channel,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_schedule_quota(code: str, label: str) -> WeightedScheduleQuota:
    """Starts a weighted schedule quota in status open."""
    return WeightedScheduleQuota(
        code=code,
        label=label,
        floor_value=0.0,
        external_ref="",
        batch_size=0,
        channel="",
        sequence=0,
        status=WeightedScheduleQuotaStatus.OPEN,
    )


class WeightedScheduleQuotaRule(Protocol):
    """A rule a weighted schedule quota must pass. Check returns its problems, or none."""

    def check(self, item: WeightedScheduleQuota) -> list[str]: ...


@dataclass
class WeightedScheduleQuotaCodeLengthRule:
    max_length: int

    def check(self, item: WeightedScheduleQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedScheduleQuotaRequiredChannelRule:
    message: str

    def check(self, item: WeightedScheduleQuota) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedScheduleQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedScheduleQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class WeightedScheduleQuotaValidator:
    """Runs every rule of a weighted schedule quota."""

    rules: list[WeightedScheduleQuotaRule]

    def validate(self, item: WeightedScheduleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedScheduleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedScheduleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schedule_quota_validator() -> WeightedScheduleQuotaValidator:
    return WeightedScheduleQuotaValidator(
        rules=[WeightedScheduleQuotaCodeLengthRule(max_length=1000), WeightedScheduleQuotaRequiredChannelRule(message="weighted schedule quota needs a value"), WeightedScheduleQuotaAllowedLabelRule(allowed=["rolling", "batched", "capped"])],
    )


class WeightedScheduleQuotaStore(Protocol):
    """Keeps weighted schedule quotas by code."""

    def find(self, code: str) -> WeightedScheduleQuota | None: ...

    def save(self, item: WeightedScheduleQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedScheduleQuota]: ...


@dataclass
class MemoryWeightedScheduleQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedScheduleQuota]
    order: list[str]

    def find(self, code: str) -> WeightedScheduleQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedScheduleQuota) -> None:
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

    def list(self) -> list[WeightedScheduleQuota]:
        out: list[WeightedScheduleQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_schedule_quota_store() -> WeightedScheduleQuotaStore:
    return MemoryWeightedScheduleQuotaStore(items={}, order=[])


@dataclass
class CachedWeightedScheduleQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedScheduleQuotaStore
    entries: dict[str, WeightedScheduleQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedScheduleQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedScheduleQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedScheduleQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedScheduleQuota]:
        return self.inner.list()


def new_cached_weighted_schedule_quota_store(
    inner: MemoryWeightedScheduleQuotaStore,
    ttl: int,
    clock: Clock,
) -> WeightedScheduleQuotaStore:
    return CachedWeightedScheduleQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedScheduleQuotaQuery:
    """Selects weighted schedule quotas. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedScheduleQuota) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedScheduleQuota]) -> list[WeightedScheduleQuota]:
        matched: list[WeightedScheduleQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_schedule_quotas(
    store: WeightedScheduleQuotaStore,
    query: WeightedScheduleQuotaQuery,
) -> list[WeightedScheduleQuota]:
    return query.apply(store.list())


@dataclass
class WeightedScheduleQuotaView:
    """How screens and exports show a weighted schedule quota."""

    code: str
    label: str
    floor_value_text: str
    external_ref_text: str
    batch_size: str
    channel: str
    sequence: str
    status_label: str


def to_weighted_schedule_quota_view(item: WeightedScheduleQuota) -> WeightedScheduleQuotaView:
    return WeightedScheduleQuotaView(
        code=item.code,
        label=item.label,
        floor_value_text=format(item.floor_value, ".2f"),
        external_ref_text=item.external_ref,
        batch_size=str(item.batch_size),
        channel=item.channel,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_schedule_quota_views(items: list[WeightedScheduleQuota]) -> list[WeightedScheduleQuotaView]:
    views: list[WeightedScheduleQuotaView] = []
    for item in items:
        views.append(to_weighted_schedule_quota_view(item))
    return views


def sum_weighted_schedule_quota_view(view: WeightedScheduleQuotaView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_batch_size = int(view.batch_size)
    parsed_sequence = int(view.sequence)
    return parsed_floor_value + float(parsed_batch_size) + float(parsed_sequence)


def weighted_schedule_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_weighted_schedule_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-schedule-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_weighted_schedule_quota(score: float) -> str:
    """Names the band a weighted schedule quota score falls in."""
    if score < 23.2:
        return "high"
    if score < 92.3:
        return "low"
    return "medium"


def weighted_schedule_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21824.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21824.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_capped_cell_run_targets_for_quota(items: list[CappedCellRunTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_weighted_schedule_quotas_from_target(items: list[CappedCellRunTarget]) -> list[WeightedScheduleQuota]:
    out: list[WeightedScheduleQuota] = []
    for item in items:
        derived = new_weighted_schedule_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_weighted_schedule_quota(item: WeightedScheduleQuota) -> str:
    return classify_capped_cell_run_rollup(item.weighted_load())
