"""Partition plan audits: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_digest.manual_replay_digest import ManualReplayDigest
from acme_data.domains.streaming.replay.replay_digest.replay_threshold import normalize_replay_threshold_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PartitionPlanAuditStatus(StrEnum):
    """Where a partition plan audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PartitionPlanAudit:
    """A partition plan audit. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    grace_days: int
    starts_at: int
    tags: list[str]
    sample_rate: float
    owner_id: str
    ends_at: int
    status: PartitionPlanAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanAuditStatus) -> bool:
        match self.status:
            case PartitionPlanAuditStatus.DRAFT:
                return next_ == PartitionPlanAuditStatus.SUSPENDED or next_ == PartitionPlanAuditStatus.CLOSED
            case PartitionPlanAuditStatus.PENDING:
                return next_ == PartitionPlanAuditStatus.ACTIVE or next_ == PartitionPlanAuditStatus.CLOSED
            case PartitionPlanAuditStatus.ACTIVE:
                match next_:
                    case PartitionPlanAuditStatus.CLOSED:
                        return True
                return False
            case PartitionPlanAuditStatus.SUSPENDED:
                return next_ == PartitionPlanAuditStatus.CLOSED
        return False

    def move_to(self, next_: PartitionPlanAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.grace_days) + float(self.starts_at), 2)

    def copy(self) -> PartitionPlanAudit:
        return PartitionPlanAudit(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            grace_days=self.grace_days,
            starts_at=self.starts_at,
            tags=self.tags,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_partition_plan_audit(code: str, name: str) -> PartitionPlanAudit:
    """Starts a partition plan audit in status draft."""
    return PartitionPlanAudit(
        code=code,
        name=name,
        owner_team="",
        grace_days=0,
        starts_at=0,
        tags=[],
        sample_rate=0.0,
        owner_id="",
        ends_at=0,
        status=PartitionPlanAuditStatus.DRAFT,
    )


class PartitionPlanAuditRule(Protocol):
    """A rule a partition plan audit must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanAudit) -> list[str]: ...


@dataclass
class PartitionPlanAuditTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PartitionPlanAudit) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PartitionPlanAuditSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanAudit) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanAuditRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanAuditEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanAudit) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanAuditNameLengthRule:
    max_length: int

    def check(self, item: PartitionPlanAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanAuditValidator:
    """Runs every rule of a partition plan audit."""

    rules: list[PartitionPlanAuditRule]

    def validate(self, item: PartitionPlanAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_audit_validator() -> PartitionPlanAuditValidator:
    return PartitionPlanAuditValidator(
        rules=[PartitionPlanAuditTagsLimitRule(max_count=64, banned=[]), PartitionPlanAuditSampleRateRangeRule(min=4.6, max=3921.7), PartitionPlanAuditRequiredNameRule(message="partition plan audit needs an entry"), PartitionPlanAuditEndsAtRangeRule(min=64, max=86400), PartitionPlanAuditNameLengthRule(max_length=86400)],
    )


class PartitionPlanAuditStore(Protocol):
    """Keeps partition plan audits by code."""

    def find(self, code: str) -> PartitionPlanAudit | None: ...

    def save(self, item: PartitionPlanAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanAudit]: ...


@dataclass
class MemoryPartitionPlanAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanAudit]
    order: list[str]

    def find(self, code: str) -> PartitionPlanAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanAudit) -> None:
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

    def list(self) -> list[PartitionPlanAudit]:
        out: list[PartitionPlanAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_audit_store() -> PartitionPlanAuditStore:
    return MemoryPartitionPlanAuditStore(items={}, order=[])


@dataclass
class CachedPartitionPlanAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanAuditStore
    entries: dict[str, PartitionPlanAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanAudit]:
        return self.inner.list()


def new_cached_partition_plan_audit_store(
    inner: MemoryPartitionPlanAuditStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanAuditStore:
    return CachedPartitionPlanAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanAuditQuery:
    """Selects partition plan audits. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanAudit]) -> list[PartitionPlanAudit]:
        matched: list[PartitionPlanAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_audits(
    store: PartitionPlanAuditStore,
    query: PartitionPlanAuditQuery,
) -> list[PartitionPlanAudit]:
    return query.apply(store.list())


class PartitionPlanAuditModifier(Protocol):
    """One step of the partition plan audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanAudit, value: float) -> float: ...


@dataclass
class MinimumPartitionPlanAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PartitionPlanAuditEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PartitionPlanAudit, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FlaggedPartitionPlanAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamPartitionPlanAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PartitionPlanAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanAuditEngine:
    """Runs the partition plan audit steps in order and keeps a trace of each."""

    steps: list[PartitionPlanAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanAudit) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PartitionPlanAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_audit_engine(flags: Registry) -> PartitionPlanAuditEngine:
    return PartitionPlanAuditEngine(
        steps=[MinimumPartitionPlanAuditAdjuster(minimum=12.7), PartitionPlanAuditEndsAtOffsetAdjuster(weight=0.18), FlaggedPartitionPlanAuditAdjuster(flags=flags, flag="partition-plan-audit-lenient", percent=6.3), OwnerTeamPartitionPlanAuditAdjuster(factors={"west": 1.11, "east": 1.08, "online": 1.09})],
        trace=[],
        floor=4.4,
        ceiling=36088.4,
    )


def partition_plan_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def partition_plan_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_partition_plan_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_manual_replay_digests_for_audit(items: list[ManualReplayDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_partition_plan_audits_from_digest(items: list[ManualReplayDigest]) -> list[PartitionPlanAudit]:
    out: list[PartitionPlanAudit] = []
    for item in items:
        derived = new_partition_plan_audit(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_partition_plan_audit(item: PartitionPlanAudit) -> str:
    return normalize_replay_threshold_code(item.code)
