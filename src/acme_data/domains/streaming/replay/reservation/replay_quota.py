"""Replay quotas: the record, its validation rules, stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_manifest import ConsumerLagManifest
from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_plan import classify_consumer_lag_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayQuotaStatus(StrEnum):
    """Where a replay quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ReplayQuota:
    """The record of a replay quota and its current status."""

    code: str
    title: str
    locale: str
    ratio: float
    row_count: int
    column: str
    ends_at: int
    reviewer: str
    grace_days: int
    expires_at: int
    status: ReplayQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ReplayQuotaStatus) -> bool:
        match self.status:
            case ReplayQuotaStatus.IDLE:
                return next_ == ReplayQuotaStatus.WARMING
            case ReplayQuotaStatus.WARMING:
                return next_ == ReplayQuotaStatus.STOPPED
            case ReplayQuotaStatus.READY:
                return next_ == ReplayQuotaStatus.DRAINING
            case ReplayQuotaStatus.DRAINING:
                match next_:
                    case ReplayQuotaStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.expires_at) - float(self.row_count), 2)

    def copy(self) -> ReplayQuota:
        return ReplayQuota(
            code=self.code,
            title=self.title,
            locale=self.locale,
            ratio=self.ratio,
            row_count=self.row_count,
            column=self.column,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_replay_quota(code: str, title: str) -> ReplayQuota:
    """Starts a replay quota in status idle."""
    return ReplayQuota(
        code=code,
        title=title,
        locale="",
        ratio=0.0,
        row_count=0,
        column="",
        ends_at=0,
        reviewer="",
        grace_days=0,
        expires_at=0,
        status=ReplayQuotaStatus.IDLE,
    )


class ReplayQuotaRule(Protocol):
    """A rule a replay quota must pass. Check returns its problems, or none."""

    def check(self, item: ReplayQuota) -> list[str]: ...


@dataclass
class ReplayQuotaColumnLengthRule:
    max_length: int

    def check(self, item: ReplayQuota) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayQuotaRequiredCodeRule:
    message: str

    def check(self, item: ReplayQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayQuotaEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ReplayQuota) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ReplayQuota) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ReplayQuotaRequiredColumnRule:
    message: str

    def check(self, item: ReplayQuota) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayQuotaValidator:
    """Runs every rule of a replay quota."""

    rules: list[ReplayQuotaRule]

    def validate(self, item: ReplayQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_quota_validator() -> ReplayQuotaValidator:
    return ReplayQuotaValidator(
        rules=[ReplayQuotaColumnLengthRule(max_length=255), ReplayQuotaRequiredCodeRule(message="replay quota needs a value"), ReplayQuotaEndsAtRangeRule(min=16, max=120), ReplayQuotaGraceDaysRangeRule(min=16, max=80), ReplayQuotaRequiredColumnRule(message="replay quota needs an entry")],
    )


class ReplayQuotaStore(Protocol):
    """Keeps replay quotas by code."""

    def find(self, code: str) -> ReplayQuota | None: ...

    def save(self, item: ReplayQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayQuota]: ...


@dataclass
class MemoryReplayQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayQuota]
    order: list[str]

    def find(self, code: str) -> ReplayQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayQuota) -> None:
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

    def list(self) -> list[ReplayQuota]:
        out: list[ReplayQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_quota_store() -> ReplayQuotaStore:
    return MemoryReplayQuotaStore(items={}, order=[])


@dataclass
class CachedReplayQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayQuotaStore
    entries: dict[str, ReplayQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayQuota]:
        return self.inner.list()


def new_cached_replay_quota_store(inner: MemoryReplayQuotaStore, ttl: int, clock: Clock) -> ReplayQuotaStore:
    return CachedReplayQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayQuotaQuery:
    """Selects replay quotas. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayQuota) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayQuota]) -> list[ReplayQuota]:
        matched: list[ReplayQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_quotas(store: ReplayQuotaStore, query: ReplayQuotaQuery) -> list[ReplayQuota]:
    return query.apply(store.list())


class ReplayQuotaModifier(Protocol):
    """One step of the replay quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayQuota, value: float) -> float: ...


@dataclass
class FlaggedReplayQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapReplayQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumReplayQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleReplayQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ReplayQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentReplayQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayQuotaRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ReplayQuota, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class ReplayQuotaEngine:
    """Runs the replay quota steps in order and keeps a trace of each."""

    steps: list[ReplayQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayQuota) -> float:
        current = item.projected_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_quota_engine(flags: Registry) -> ReplayQuotaEngine:
    return ReplayQuotaEngine(
        steps=[FlaggedReplayQuotaAdjuster(flags=flags, flag="replay-quota-seasonal", percent=3.3), CapReplayQuotaAdjuster(cap=18462.0), MinimumReplayQuotaAdjuster(minimum=44.6), LocaleReplayQuotaAdjuster(factors={"east": 0.85, "west": 1.08}), PercentReplayQuotaAdjuster(percent=0.6), ReplayQuotaRowCountOffsetAdjuster(weight=1.53)],
        trace=[],
        floor=1.0,
        ceiling=31075.8,
    )


@dataclass
class ReplayQuotaView:
    """How screens and exports show a replay quota."""

    code: str
    title: str
    locale_text: str
    ratio: str
    row_count: str
    column: str
    ends_at: str
    reviewer_text: str
    grace_days: str
    expires_at_text: str
    status_label: str


def to_replay_quota_view(item: ReplayQuota) -> ReplayQuotaView:
    return ReplayQuotaView(
        code=truncate(item.code, 80),
        title=item.title,
        locale_text=truncate(item.locale, 120),
        ratio=format(item.ratio, ".2f"),
        row_count=str(item.row_count),
        column=item.column,
        ends_at=str(item.ends_at),
        reviewer_text=truncate(item.reviewer, 80),
        grace_days=str(item.grace_days),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_replay_quota_views(items: list[ReplayQuota]) -> list[ReplayQuotaView]:
    views: list[ReplayQuotaView] = []
    for item in items:
        views.append(to_replay_quota_view(item))
    return views


def sum_replay_quota_view(view: ReplayQuotaView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_row_count = int(view.row_count)
    parsed_ends_at = int(view.ends_at)
    return parsed_ratio + float(parsed_row_count) + float(parsed_ends_at)


@dataclass
class ReplayQuotaReport:
    """Totals of replay quotas by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_replay_quota_report(title: str, items: list[ReplayQuota], clock: Clock) -> ReplayQuotaReport:
    groups: dict[str, list[ReplayQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ReplayQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_replay_quota(score: float) -> str:
    """Names the band a replay quota score falls in."""
    if score < 30.0:
        return "critical"
    if score < 40.3:
        return "medium"
    if score < 48.2:
        return "watch"
    if score < 75.3:
        return "high"
    return "elevated"


def replay_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def replay_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_consumer_lag_manifests_for_quota(items: list[ConsumerLagManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_replay_quotas_from_manifest(items: list[ConsumerLagManifest]) -> list[ReplayQuota]:
    out: list[ReplayQuota] = []
    for item in items:
        derived = new_replay_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_replay_quota(item: ReplayQuota) -> str:
    return classify_consumer_lag_plan(item.projected_exposure())
