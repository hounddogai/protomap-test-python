"""Pending classification groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingClassificationGroupStatus(StrEnum):
    """Where a pending classification group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingClassificationGroup:
    """A pending classification group. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    ends_at: int
    score: float
    channel: str
    budget: float
    retries: int
    checksum: str
    status: PendingClassificationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingClassificationGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingClassificationGroupStatus) -> bool:
        match self.status:
            case PendingClassificationGroupStatus.DRAFT:
                return next_ == PendingClassificationGroupStatus.PENDING
            case PendingClassificationGroupStatus.PENDING:
                match next_:
                    case PendingClassificationGroupStatus.SUSPENDED:
                        return True
                return False
            case PendingClassificationGroupStatus.ACTIVE:
                match next_:
                    case PendingClassificationGroupStatus.SUSPENDED | PendingClassificationGroupStatus.CLOSED:
                        return True
                return False
            case PendingClassificationGroupStatus.SUSPENDED:
                return next_ == PendingClassificationGroupStatus.CLOSED
        return False

    def move_to(self, next_: PendingClassificationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending classification group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'pending classification group'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.retries) * self.score, 2)

    def copy(self) -> PendingClassificationGroup:
        return PendingClassificationGroup(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            score=self.score,
            channel=self.channel,
            budget=self.budget,
            retries=self.retries,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_classification_group(code: str, label: str) -> PendingClassificationGroup:
    """Starts a pending classification group in status draft."""
    return PendingClassificationGroup(
        code=code,
        label=label,
        feature_name="",
        ends_at=0,
        score=0.0,
        channel="",
        budget=0.0,
        retries=0,
        checksum="",
        status=PendingClassificationGroupStatus.DRAFT,
    )


class PendingClassificationGroupRule(Protocol):
    """A rule a pending classification group must pass. Check returns its problems, or none."""

    def check(self, item: PendingClassificationGroup) -> list[str]: ...


@dataclass
class PendingClassificationGroupChannelLengthRule:
    max_length: int

    def check(self, item: PendingClassificationGroup) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationGroupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingClassificationGroup) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingClassificationGroupRequiredCodeRule:
    message: str

    def check(self, item: PendingClassificationGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingClassificationGroupLabelLengthRule:
    max_length: int

    def check(self, item: PendingClassificationGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationGroupScoreRangeRule:
    min: float
    max: float

    def check(self, item: PendingClassificationGroup) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class PendingClassificationGroupRequiredChannelRule:
    message: str

    def check(self, item: PendingClassificationGroup) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingClassificationGroupValidator:
    """Runs every rule of a pending classification group."""

    rules: list[PendingClassificationGroupRule]

    def validate(self, item: PendingClassificationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingClassificationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingClassificationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_classification_group_validator() -> PendingClassificationGroupValidator:
    return PendingClassificationGroupValidator(
        rules=[PendingClassificationGroupChannelLengthRule(max_length=64), PendingClassificationGroupEndsAtRangeRule(min=80, max=80), PendingClassificationGroupRequiredCodeRule(message="pending classification group needs this field"), PendingClassificationGroupLabelLengthRule(max_length=1000), PendingClassificationGroupScoreRangeRule(min=6.9, max=1447.5), PendingClassificationGroupRequiredChannelRule(message="pending classification group needs an entry")],
    )


class PendingClassificationGroupStore(Protocol):
    """Keeps pending classification groups by code."""

    def find(self, code: str) -> PendingClassificationGroup | None: ...

    def save(self, item: PendingClassificationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingClassificationGroup]: ...


@dataclass
class MemoryPendingClassificationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingClassificationGroup]
    order: list[str]

    def find(self, code: str) -> PendingClassificationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingClassificationGroup) -> None:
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

    def list(self) -> list[PendingClassificationGroup]:
        out: list[PendingClassificationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_classification_group_store() -> PendingClassificationGroupStore:
    return MemoryPendingClassificationGroupStore(items={}, order=[])


@dataclass
class CachedPendingClassificationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingClassificationGroupStore
    entries: dict[str, PendingClassificationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingClassificationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingClassificationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingClassificationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingClassificationGroup]:
        return self.inner.list()


def new_cached_pending_classification_group_store(
    inner: MemoryPendingClassificationGroupStore,
    ttl: int,
    clock: Clock,
) -> PendingClassificationGroupStore:
    return CachedPendingClassificationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingClassificationGroupQuery:
    """Selects pending classification groups. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingClassificationGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingClassificationGroup]) -> list[PendingClassificationGroup]:
        matched: list[PendingClassificationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_classification_groups(
    store: PendingClassificationGroupStore,
    query: PendingClassificationGroupQuery,
) -> list[PendingClassificationGroup]:
    return query.apply(store.list())


class PendingClassificationGroupModifier(Protocol):
    """One step of the pending classification group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingClassificationGroup, value: float) -> float: ...


@dataclass
class CapPendingClassificationGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingClassificationGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelPendingClassificationGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PendingClassificationGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingClassificationGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingClassificationGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingClassificationGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingClassificationGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingClassificationGroupEngine:
    """Runs the pending classification group steps in order and keeps a trace of each."""

    steps: list[PendingClassificationGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingClassificationGroup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingClassificationGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_classification_group_engine(flags: Registry) -> PendingClassificationGroupEngine:
    return PendingClassificationGroupEngine(
        steps=[CapPendingClassificationGroupAdjuster(cap=35803.0), ChannelPendingClassificationGroupAdjuster(factors={"retail": 0.9, "online": 1.26}), RoundingPendingClassificationGroupAdjuster(step=0.1), FlaggedPendingClassificationGroupAdjuster(flags=flags, flag="pending-classification-group-default", percent=1.1)],
        trace=[],
        floor=4.1,
        ceiling=30430.0,
    )


def pending_classification_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_pending_classification_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-classification-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
