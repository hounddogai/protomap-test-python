"""Certification milestones: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CertificationMilestoneStatus(StrEnum):
    """Where a certification milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CertificationMilestone:
    """A certification milestone. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    revision: int
    starts_at: int
    timezone: str
    status: CertificationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CertificationMilestoneStatus) -> bool:
        match self.status:
            case CertificationMilestoneStatus.DRAFT:
                return next_ == CertificationMilestoneStatus.PENDING
            case CertificationMilestoneStatus.PENDING:
                match next_:
                    case CertificationMilestoneStatus.CLOSED:
                        return True
                return False
            case CertificationMilestoneStatus.ACTIVE:
                match next_:
                    case CertificationMilestoneStatus.SUSPENDED | CertificationMilestoneStatus.CLOSED:
                        return True
                return False
            case CertificationMilestoneStatus.SUSPENDED:
                match next_:
                    case CertificationMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'certification milestone'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.starts_at) + float(self.revision), 2)

    def copy(self) -> CertificationMilestone:
        return CertificationMilestone(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            revision=self.revision,
            starts_at=self.starts_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_certification_milestone(code: str, title: str) -> CertificationMilestone:
    """Starts a certification milestone in status draft."""
    return CertificationMilestone(
        code=code,
        title=title,
        job_id="",
        revision=0,
        starts_at=0,
        timezone="",
        status=CertificationMilestoneStatus.DRAFT,
    )


class CertificationMilestoneStore(Protocol):
    """Keeps certification milestones by code."""

    def find(self, code: str) -> CertificationMilestone | None: ...

    def save(self, item: CertificationMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationMilestone]: ...


@dataclass
class MemoryCertificationMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationMilestone]
    order: list[str]

    def find(self, code: str) -> CertificationMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationMilestone) -> None:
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

    def list(self) -> list[CertificationMilestone]:
        out: list[CertificationMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_milestone_store() -> CertificationMilestoneStore:
    return MemoryCertificationMilestoneStore(items={}, order=[])


@dataclass
class CachedCertificationMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationMilestoneStore
    entries: dict[str, CertificationMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationMilestone]:
        return self.inner.list()


def new_cached_certification_milestone_store(
    inner: MemoryCertificationMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CertificationMilestoneStore:
    return CachedCertificationMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationMilestoneQuery:
    """Selects certification milestones. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationMilestone]) -> list[CertificationMilestone]:
        matched: list[CertificationMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_milestones(
    store: CertificationMilestoneStore,
    query: CertificationMilestoneQuery,
) -> list[CertificationMilestone]:
    return query.apply(store.list())


class CertificationMilestoneAdjuster(Protocol):
    """One step of the certification milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationMilestone, value: float) -> float: ...


@dataclass
class PercentCertificationMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCertificationMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCertificationMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleCertificationMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CertificationMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationMilestoneEngine:
    """Runs the certification milestone steps in order and keeps a trace of each."""

    steps: list[CertificationMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationMilestone) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_milestone_engine() -> CertificationMilestoneEngine:
    return CertificationMilestoneEngine(
        steps=[PercentCertificationMilestoneAdjuster(percent=3.4), CapCertificationMilestoneAdjuster(cap=28156.0), TieredCertificationMilestoneAdjuster(bounds=[605.0, 2948.0, 4020.0, 4043.0], rates=[1.13, 1.11, 0.94, 0.95]), TitleCertificationMilestoneAdjuster(factors={"south": 1.03, "east": 1.29, "online": 0.87})],
        trace=[],
        floor=1.9,
        ceiling=76865.4,
    )


def classify_certification_milestone(score: float) -> str:
    """Names the band a certification milestone score falls in."""
    if score < 3.9:
        return "watch"
    if score < 67.3:
        return "elevated"
    if score < 80.0:
        return "low"
    if score < 85.9:
        return "medium"
    return "critical"


def certification_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_certification_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_certification_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
