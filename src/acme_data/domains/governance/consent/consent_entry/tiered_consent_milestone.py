"""Tiered consent milestones: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_manifest.batched_audit_notice import (
    BatchedAuditNotice,
    batched_audit_notice_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredConsentMilestoneStatus(StrEnum):
    """Where a tiered consent milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredConsentMilestone:
    """One tiered consent milestone, with what the planners need to act on it."""

    code: str
    label: str
    amount: float
    archived: bool
    phone: str
    created_at: int
    feature_name: str
    discount: float
    ends_at: int
    status: TieredConsentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConsentMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredConsentMilestoneStatus) -> bool:
        match self.status:
            case TieredConsentMilestoneStatus.OPEN:
                match next_:
                    case TieredConsentMilestoneStatus.RESOLVED | TieredConsentMilestoneStatus.ARCHIVED:
                        return True
                return False
            case TieredConsentMilestoneStatus.IN_REVIEW:
                return next_ == TieredConsentMilestoneStatus.RESOLVED or next_ == TieredConsentMilestoneStatus.ARCHIVED
            case TieredConsentMilestoneStatus.RESOLVED:
                match next_:
                    case TieredConsentMilestoneStatus.REOPENED | TieredConsentMilestoneStatus.ARCHIVED:
                        return True
                return False
            case TieredConsentMilestoneStatus.REOPENED:
                return next_ == TieredConsentMilestoneStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredConsentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered consent milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.created_at) * float(self.ends_at), 2)

    def copy(self) -> TieredConsentMilestone:
        return TieredConsentMilestone(
            code=self.code,
            label=self.label,
            amount=self.amount,
            archived=self.archived,
            phone=self.phone,
            created_at=self.created_at,
            feature_name=self.feature_name,
            discount=self.discount,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_consent_milestone(code: str, label: str) -> TieredConsentMilestone:
    """Starts a tiered consent milestone in status open."""
    return TieredConsentMilestone(
        code=code,
        label=label,
        amount=0.0,
        archived=False,
        phone="",
        created_at=0,
        feature_name="",
        discount=0.0,
        ends_at=0,
        status=TieredConsentMilestoneStatus.OPEN,
    )


class TieredConsentMilestoneRule(Protocol):
    """A rule a tiered consent milestone must pass. Check returns its problems, or none."""

    def check(self, item: TieredConsentMilestone) -> list[str]: ...


@dataclass
class TieredConsentMilestoneRequiredFeatureNameRule:
    message: str

    def check(self, item: TieredConsentMilestone) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredConsentMilestoneCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredConsentMilestone) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredConsentMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: TieredConsentMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConsentMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: TieredConsentMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConsentMilestoneFeatureNameLengthRule:
    max_length: int

    def check(self, item: TieredConsentMilestone) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConsentMilestoneArchivedGuardRule:
    limit: float

    def check(self, item: TieredConsentMilestone) -> list[str]:
        if item.archived and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredConsentMilestoneValidator:
    """Runs every rule of a tiered consent milestone."""

    rules: list[TieredConsentMilestoneRule]

    def validate(self, item: TieredConsentMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConsentMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConsentMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_consent_milestone_validator() -> TieredConsentMilestoneValidator:
    return TieredConsentMilestoneValidator(
        rules=[TieredConsentMilestoneRequiredFeatureNameRule(message="tiered consent milestone needs a value"), TieredConsentMilestoneCreatedAtRangeRule(min=32, max=3600), TieredConsentMilestoneLabelLengthRule(max_length=32), TieredConsentMilestoneCodeLengthRule(max_length=120), TieredConsentMilestoneFeatureNameLengthRule(max_length=32), TieredConsentMilestoneArchivedGuardRule(limit=2.1)],
    )


class TieredConsentMilestoneStore(Protocol):
    """Keeps tiered consent milestones by code."""

    def find(self, code: str) -> TieredConsentMilestone | None: ...

    def save(self, item: TieredConsentMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConsentMilestone]: ...


@dataclass
class MemoryTieredConsentMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConsentMilestone]
    order: list[str]

    def find(self, code: str) -> TieredConsentMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConsentMilestone) -> None:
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

    def list(self) -> list[TieredConsentMilestone]:
        out: list[TieredConsentMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_consent_milestone_store() -> TieredConsentMilestoneStore:
    return MemoryTieredConsentMilestoneStore(items={}, order=[])


@dataclass
class CachedTieredConsentMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConsentMilestoneStore
    entries: dict[str, TieredConsentMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConsentMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConsentMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConsentMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConsentMilestone]:
        return self.inner.list()


def new_cached_tiered_consent_milestone_store(
    inner: MemoryTieredConsentMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TieredConsentMilestoneStore:
    return CachedTieredConsentMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConsentMilestoneQuery:
    """Selects tiered consent milestones. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConsentMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConsentMilestone]) -> list[TieredConsentMilestone]:
        matched: list[TieredConsentMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_consent_milestones(
    store: TieredConsentMilestoneStore,
    query: TieredConsentMilestoneQuery,
) -> list[TieredConsentMilestone]:
    return query.apply(store.list())


class TieredConsentMilestoneStep(Protocol):
    """One step of the tiered consent milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredConsentMilestone, value: float) -> float: ...


@dataclass
class RoundingTieredConsentMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredConsentMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelTieredConsentMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredConsentMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredConsentMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredConsentMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredConsentMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredConsentMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTieredConsentMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredConsentMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsentMilestoneEngine:
    """Runs the tiered consent milestone steps in order and keeps a trace of each."""

    steps: list[TieredConsentMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredConsentMilestone) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredConsentMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_consent_milestone_engine(flags: Registry) -> TieredConsentMilestoneEngine:
    return TieredConsentMilestoneEngine(
        steps=[RoundingTieredConsentMilestoneAdjuster(step=5.0), LabelTieredConsentMilestoneAdjuster(factors={"east": 0.75, "north": 1.11}), MinimumTieredConsentMilestoneAdjuster(minimum=5.5), TieredTieredConsentMilestoneAdjuster(bounds=[6361.0, 7651.0, 8535.0], rates=[0.99, 1.05, 1.01]), FlaggedTieredConsentMilestoneAdjuster(flags=flags, flag="tiered-consent-milestone-regional", percent=-9.5)],
        trace=[],
        floor=4.0,
        ceiling=10214.6,
    )


@dataclass
class TieredConsentMilestoneReport:
    """Totals of tiered consent milestones by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_tiered_consent_milestone_report(
    title: str,
    items: list[TieredConsentMilestone],
    clock: Clock,
) -> TieredConsentMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredConsentMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_consent_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def tiered_consent_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_audit_notices_for_milestone(items: list[BatchedAuditNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_tiered_consent_milestones_from_notice(items: list[BatchedAuditNotice]) -> list[TieredConsentMilestone]:
    out: list[TieredConsentMilestone] = []
    for item in items:
        derived = new_tiered_consent_milestone(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_tiered_consent_milestone(item: TieredConsentMilestone) -> str:
    return batched_audit_notice_bucket(item.weighted_volume())
