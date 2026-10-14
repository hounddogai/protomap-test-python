"""Rollback profiles: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.draft.feature_view_draft import feature_view_draft_bucket
from acme_data.domains.mlops.feature_view.draft.feature_view_record import FeatureViewRecord
from acme_data.domains.mlops.rollback.rollback_quota.adaptive_rollback_threshold import AdaptiveRollbackThreshold
from acme_data.domains.mlops.rollback.rollback_quota.pending_rollback_quota import (
    normalize_pending_rollback_quota_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackProfileStatus(StrEnum):
    """Where a rollback profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollbackProfile:
    """One rollback profile, with what the planners need to act on it."""

    code: str
    title: str
    priority: int
    partition: str
    checksum: str
    grace_days: int
    tags: list[str]
    watermark: int
    phone: str
    contact_email: str
    maximum: float
    status: RollbackProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollbackProfileStatus) -> bool:
        match self.status:
            case RollbackProfileStatus.NEW:
                match next_:
                    case RollbackProfileStatus.RUNNING | RollbackProfileStatus.DONE:
                        return True
                return False
            case RollbackProfileStatus.QUEUED:
                match next_:
                    case RollbackProfileStatus.RUNNING | RollbackProfileStatus.FAILED:
                        return True
                return False
            case RollbackProfileStatus.RUNNING:
                return next_ == RollbackProfileStatus.DONE
            case RollbackProfileStatus.DONE:
                match next_:
                    case RollbackProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.watermark) - self.maximum, 2)

    def copy(self) -> RollbackProfile:
        return RollbackProfile(
            code=self.code,
            title=self.title,
            priority=self.priority,
            partition=self.partition,
            checksum=self.checksum,
            grace_days=self.grace_days,
            tags=self.tags,
            watermark=self.watermark,
            phone=self.phone,
            contact_email=self.contact_email,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rollback_profile(code: str, title: str) -> RollbackProfile:
    """Starts a rollback profile in status new."""
    return RollbackProfile(
        code=code,
        title=title,
        priority=0,
        partition="",
        checksum="",
        grace_days=0,
        tags=[],
        watermark=0,
        phone="",
        contact_email="",
        maximum=0.0,
        status=RollbackProfileStatus.NEW,
    )


class RollbackProfileRule(Protocol):
    """A rule a rollback profile must pass. Check returns its problems, or none."""

    def check(self, item: RollbackProfile) -> list[str]: ...


@dataclass
class RollbackProfileRequiredChecksumRule:
    message: str

    def check(self, item: RollbackProfile) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackProfileRequiredTitleRule:
    message: str

    def check(self, item: RollbackProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollbackProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RollbackProfilePartitionLengthRule:
    max_length: int

    def check(self, item: RollbackProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackProfileChecksumLengthRule:
    max_length: int

    def check(self, item: RollbackProfile) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackProfileTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RollbackProfile) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RollbackProfileValidator:
    """Runs every rule of a rollback profile."""

    rules: list[RollbackProfileRule]

    def validate(self, item: RollbackProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_profile_validator() -> RollbackProfileValidator:
    return RollbackProfileValidator(
        rules=[RollbackProfileRequiredChecksumRule(message="rollback profile needs a value"), RollbackProfileRequiredTitleRule(message="rollback profile needs this field"), RollbackProfileAllowedCodeRule(allowed=["fallback", "primary"]), RollbackProfilePartitionLengthRule(max_length=32), RollbackProfileChecksumLengthRule(max_length=32), RollbackProfileTagsLimitRule(max_count=3600, banned=[])],
    )


class RollbackProfileStore(Protocol):
    """Keeps rollback profiles by code."""

    def find(self, code: str) -> RollbackProfile | None: ...

    def save(self, item: RollbackProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackProfile]: ...


@dataclass
class MemoryRollbackProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackProfile]
    order: list[str]

    def find(self, code: str) -> RollbackProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackProfile) -> None:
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

    def list(self) -> list[RollbackProfile]:
        out: list[RollbackProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_profile_store() -> RollbackProfileStore:
    return MemoryRollbackProfileStore(items={}, order=[])


@dataclass
class CachedRollbackProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackProfileStore
    entries: dict[str, RollbackProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackProfile]:
        return self.inner.list()


def new_cached_rollback_profile_store(
    inner: MemoryRollbackProfileStore,
    ttl: int,
    clock: Clock,
) -> RollbackProfileStore:
    return CachedRollbackProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackProfileQuery:
    """Selects rollback profiles. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackProfile]) -> list[RollbackProfile]:
        matched: list[RollbackProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_profiles(store: RollbackProfileStore, query: RollbackProfileQuery) -> list[RollbackProfile]:
    return query.apply(store.list())


@dataclass
class RollbackProfileView:
    """How screens and exports show a rollback profile."""

    code: str
    title: str
    priority: str
    partition_text: str
    checksum: str
    grace_days: str
    watermark: str
    phone: str
    contact_email: str
    maximum: str
    status_label: str


def to_rollback_profile_view(item: RollbackProfile) -> RollbackProfileView:
    return RollbackProfileView(
        code=item.code,
        title=item.title,
        priority=str(item.priority),
        partition_text=item.partition,
        checksum=item.checksum,
        grace_days=str(item.grace_days),
        watermark=str(item.watermark),
        phone=item.phone,
        contact_email=item.contact_email,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_profile_views(items: list[RollbackProfile]) -> list[RollbackProfileView]:
    views: list[RollbackProfileView] = []
    for item in items:
        views.append(to_rollback_profile_view(item))
    return views


def sum_rollback_profile_view(view: RollbackProfileView) -> float:
    parsed_priority = int(view.priority)
    parsed_grace_days = int(view.grace_days)
    parsed_watermark = int(view.watermark)
    return float(parsed_priority) + float(parsed_grace_days) + float(parsed_watermark)


@dataclass
class RollbackProfileReport:
    """Totals of rollback profiles by title."""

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


def build_rollback_profile_report(title: str, items: list[RollbackProfile], clock: Clock) -> RollbackProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollbackProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47324.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47324.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rollback_profile(score: float) -> str:
    """Names the band a rollback profile score falls in."""
    if score < 53.7:
        return "low"
    if score < 87.4:
        return "watch"
    return "ok"


def summarize_adaptive_rollback_thresholds_for_profile(items: list[AdaptiveRollbackThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_rollback_profiles_from_threshold(items: list[AdaptiveRollbackThreshold]) -> list[RollbackProfile]:
    out: list[RollbackProfile] = []
    for item in items:
        derived = new_rollback_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_rollback_profile(item: RollbackProfile) -> str:
    return normalize_pending_rollback_quota_code(item.code)


def summarize_feature_view_records_for_profile(items: list[FeatureViewRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_rollback_profiles_from_record(items: list[FeatureViewRecord]) -> list[RollbackProfile]:
    out: list[RollbackProfile] = []
    for item in items:
        derived = new_rollback_profile(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_rollback_profile(item: RollbackProfile) -> str:
    return feature_view_draft_bucket(item.projected_volume())
