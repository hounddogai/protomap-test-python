"""Legacy join path milestones: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.notice.cache_entry_quota import CacheEntryQuota
from acme_data.domains.semantic.cache_entry.notice.global_cache_entry_quota import classify_global_cache_entry_quota
from acme_data.domains.semantic.view.notice.scheduled_view_plan import ScheduledViewPlan
from acme_data.domains.semantic.view.notice.view_profile import view_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyJoinPathMilestoneStatus(StrEnum):
    """Where a legacy join path milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyJoinPathMilestone:
    """One legacy join path milestone, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    accuracy: float
    cost: float
    visible: bool
    expires_at: int
    watermark: int
    tags: list[str]
    maximum: float
    status: LegacyJoinPathMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyJoinPathMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyJoinPathMilestoneStatus) -> bool:
        match self.status:
            case LegacyJoinPathMilestoneStatus.REQUESTED:
                return next_ == LegacyJoinPathMilestoneStatus.REVOKED
            case LegacyJoinPathMilestoneStatus.GRANTED:
                match next_:
                    case LegacyJoinPathMilestoneStatus.REVOKED | LegacyJoinPathMilestoneStatus.EXPIRED:
                        return True
                return False
            case LegacyJoinPathMilestoneStatus.REVOKED:
                return next_ == LegacyJoinPathMilestoneStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyJoinPathMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy join path milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) - self.maximum, 2)

    def copy(self) -> LegacyJoinPathMilestone:
        return LegacyJoinPathMilestone(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            accuracy=self.accuracy,
            cost=self.cost,
            visible=self.visible,
            expires_at=self.expires_at,
            watermark=self.watermark,
            tags=self.tags,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_join_path_milestone(code: str, title: str) -> LegacyJoinPathMilestone:
    """Starts a legacy join path milestone in status requested."""
    return LegacyJoinPathMilestone(
        code=code,
        title=title,
        freshness_hours=0,
        accuracy=0.0,
        cost=0.0,
        visible=False,
        expires_at=0,
        watermark=0,
        tags=[],
        maximum=0.0,
        status=LegacyJoinPathMilestoneStatus.REQUESTED,
    )


class LegacyJoinPathMilestoneRule(Protocol):
    """A rule a legacy join path milestone must pass. Check returns its problems, or none."""

    def check(self, item: LegacyJoinPathMilestone) -> list[str]: ...


@dataclass
class LegacyJoinPathMilestoneFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LegacyJoinPathMilestone) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class LegacyJoinPathMilestoneVisibleGuardRule:
    limit: int

    def check(self, item: LegacyJoinPathMilestone) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class LegacyJoinPathMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: LegacyJoinPathMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyJoinPathMilestoneAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyJoinPathMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class LegacyJoinPathMilestoneRequiredCodeRule:
    message: str

    def check(self, item: LegacyJoinPathMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyJoinPathMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: LegacyJoinPathMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyJoinPathMilestoneValidator:
    """Runs every rule of a legacy join path milestone."""

    rules: list[LegacyJoinPathMilestoneRule]

    def validate(self, item: LegacyJoinPathMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyJoinPathMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyJoinPathMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_join_path_milestone_validator() -> LegacyJoinPathMilestoneValidator:
    return LegacyJoinPathMilestoneValidator(
        rules=[LegacyJoinPathMilestoneFreshnessHoursRangeRule(min=255, max=86400), LegacyJoinPathMilestoneVisibleGuardRule(limit=64), LegacyJoinPathMilestoneCodeLengthRule(max_length=32), LegacyJoinPathMilestoneAllowedTitleRule(allowed=["batched"]), LegacyJoinPathMilestoneRequiredCodeRule(message="legacy join path milestone needs a value"), LegacyJoinPathMilestoneTitleLengthRule(max_length=80)],
    )


class LegacyJoinPathMilestoneStore(Protocol):
    """Keeps legacy join path milestones by code."""

    def find(self, code: str) -> LegacyJoinPathMilestone | None: ...

    def save(self, item: LegacyJoinPathMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyJoinPathMilestone]: ...


@dataclass
class MemoryLegacyJoinPathMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyJoinPathMilestone]
    order: list[str]

    def find(self, code: str) -> LegacyJoinPathMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyJoinPathMilestone) -> None:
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

    def list(self) -> list[LegacyJoinPathMilestone]:
        out: list[LegacyJoinPathMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_join_path_milestone_store() -> LegacyJoinPathMilestoneStore:
    return MemoryLegacyJoinPathMilestoneStore(items={}, order=[])


@dataclass
class CachedLegacyJoinPathMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyJoinPathMilestoneStore
    entries: dict[str, LegacyJoinPathMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyJoinPathMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyJoinPathMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyJoinPathMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyJoinPathMilestone]:
        return self.inner.list()


def new_cached_legacy_join_path_milestone_store(
    inner: MemoryLegacyJoinPathMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LegacyJoinPathMilestoneStore:
    return CachedLegacyJoinPathMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyJoinPathMilestoneQuery:
    """Selects legacy join path milestones. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyJoinPathMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyJoinPathMilestone]) -> list[LegacyJoinPathMilestone]:
        matched: list[LegacyJoinPathMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_join_path_milestones(
    store: LegacyJoinPathMilestoneStore,
    query: LegacyJoinPathMilestoneQuery,
) -> list[LegacyJoinPathMilestone]:
    return query.apply(store.list())


@dataclass
class LegacyJoinPathMilestoneReport:
    """Totals of legacy join path milestones by title."""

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


def build_legacy_join_path_milestone_report(
    title: str,
    items: list[LegacyJoinPathMilestone],
    clock: Clock,
) -> LegacyJoinPathMilestoneReport:
    groups: dict[str, list[LegacyJoinPathMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyJoinPathMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return LegacyJoinPathMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyJoinPathMilestoneWorkflow:
    """Moves legacy join path milestones through their life cycle and keeps a journal of what it did."""

    store: LegacyJoinPathMilestoneStore
    validator: LegacyJoinPathMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy join path milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyJoinPathMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy join path milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyJoinPathMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_join_path_milestone_workflow(
    store: LegacyJoinPathMilestoneStore,
    clock: Clock,
) -> LegacyJoinPathMilestoneWorkflow:
    return LegacyJoinPathMilestoneWorkflow(
        store=store,
        validator=default_legacy_join_path_milestone_validator(),
        clock=clock,
        journal=[],
    )


def classify_legacy_join_path_milestone(score: float) -> str:
    """Names the band a legacy join path milestone score falls in."""
    if score < 19.4:
        return "watch"
    if score < 37.6:
        return "critical"
    if score < 68.6:
        return "low"
    return "elevated"


def legacy_join_path_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25188.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25188.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_join_path_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cache_entry_quotas_for_milestone(items: list[CacheEntryQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_legacy_join_path_milestones_from_quota(items: list[CacheEntryQuota]) -> list[LegacyJoinPathMilestone]:
    out: list[LegacyJoinPathMilestone] = []
    for item in items:
        derived = new_legacy_join_path_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_legacy_join_path_milestone_extra(item: LegacyJoinPathMilestone) -> str:
    return classify_global_cache_entry_quota(item.adjusted_total())


def summarize_scheduled_view_plans_for_milestone(items: list[ScheduledViewPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_legacy_join_path_milestones_from_plan(items: list[ScheduledViewPlan]) -> list[LegacyJoinPathMilestone]:
    out: list[LegacyJoinPathMilestone] = []
    for item in items:
        derived = new_legacy_join_path_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_legacy_join_path_milestone(item: LegacyJoinPathMilestone) -> float:
    return view_profile_weight(6, True)
