"""Certification snapshots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CertificationSnapshotStatus(StrEnum):
    """Where a certification snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CertificationSnapshot:
    """The record of a certification snapshot and its current status."""

    code: str
    name: str
    sample_rate: float
    score: float
    updated_at: int
    status: CertificationSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationSnapshotStatus) -> bool:
        match self.status:
            case CertificationSnapshotStatus.REQUESTED:
                return next_ == CertificationSnapshotStatus.REVOKED or next_ == CertificationSnapshotStatus.EXPIRED
            case CertificationSnapshotStatus.GRANTED:
                return next_ == CertificationSnapshotStatus.REVOKED
            case CertificationSnapshotStatus.REVOKED:
                return next_ == CertificationSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: CertificationSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'certification snapshot'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.updated_at) * self.score, 2)

    def copy(self) -> CertificationSnapshot:
        return CertificationSnapshot(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            score=self.score,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_snapshot(code: str, name: str) -> CertificationSnapshot:
    """Starts a certification snapshot in status requested."""
    return CertificationSnapshot(
        code=code,
        name=name,
        sample_rate=0.0,
        score=0.0,
        updated_at=0,
        status=CertificationSnapshotStatus.REQUESTED,
    )


class CertificationSnapshotRule(Protocol):
    """A rule a certification snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CertificationSnapshot) -> list[str]: ...


@dataclass
class CertificationSnapshotRequiredNameRule:
    message: str

    def check(self, item: CertificationSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationSnapshotUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CertificationSnapshot) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class CertificationSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: CertificationSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: CertificationSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationSnapshotValidator:
    """Runs every rule of a certification snapshot."""

    rules: list[CertificationSnapshotRule]

    def validate(self, item: CertificationSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_snapshot_validator() -> CertificationSnapshotValidator:
    return CertificationSnapshotValidator(
        rules=[CertificationSnapshotRequiredNameRule(message="certification snapshot needs a value"), CertificationSnapshotUpdatedAtRangeRule(min=80, max=255), CertificationSnapshotCodePrefixRule(prefix="OPS"), CertificationSnapshotCodeLengthRule(max_length=80)],
    )


class CertificationSnapshotStore(Protocol):
    """Keeps certification snapshots by code."""

    def find(self, code: str) -> CertificationSnapshot | None: ...

    def save(self, item: CertificationSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationSnapshot]: ...


@dataclass
class MemoryCertificationSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationSnapshot]
    order: list[str]

    def find(self, code: str) -> CertificationSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationSnapshot) -> None:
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

    def list(self) -> list[CertificationSnapshot]:
        out: list[CertificationSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_snapshot_store() -> CertificationSnapshotStore:
    return MemoryCertificationSnapshotStore(items={}, order=[])


@dataclass
class CachedCertificationSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationSnapshotStore
    entries: dict[str, CertificationSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationSnapshot]:
        return self.inner.list()


def new_cached_certification_snapshot_store(
    inner: MemoryCertificationSnapshotStore,
    ttl: int,
    clock: Clock,
) -> CertificationSnapshotStore:
    return CachedCertificationSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationSnapshotQuery:
    """Selects certification snapshots. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationSnapshot]) -> list[CertificationSnapshot]:
        matched: list[CertificationSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_snapshots(
    store: CertificationSnapshotStore,
    query: CertificationSnapshotQuery,
) -> list[CertificationSnapshot]:
    return query.apply(store.list())


class CertificationSnapshotAdjuster(Protocol):
    """One step of the certification snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationSnapshot, value: float) -> float: ...


@dataclass
class TieredCertificationSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CertificationSnapshotScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: CertificationSnapshot, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedCertificationSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCertificationSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameCertificationSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CertificationSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCertificationSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CertificationSnapshotEngine:
    """Runs the certification snapshot steps in order and keeps a trace of each."""

    steps: list[CertificationSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationSnapshot) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_snapshot_engine(flags: Registry) -> CertificationSnapshotEngine:
    return CertificationSnapshotEngine(
        steps=[TieredCertificationSnapshotAdjuster(bounds=[3485.0, 6345.0, 7878.0], rates=[0.89, 0.88, 1.19]), CertificationSnapshotScoreOffsetAdjuster(weight=1.05), FlaggedCertificationSnapshotAdjuster(flags=flags, flag="certification-snapshot-primary", percent=4.7), RoundingCertificationSnapshotAdjuster(step=0.25), NameCertificationSnapshotAdjuster(factors={"online": 0.73, "east": 0.77, "west": 1.06}), CapCertificationSnapshotAdjuster(cap=9798.0)],
        trace=[],
        floor=3.9,
        ceiling=6350.6,
    )


def certification_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54299.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_certification_snapshot(score: float) -> str:
    """Names the band a certification snapshot score falls in."""
    if score < 14.3:
        return "minimal"
    if score < 73.6:
        return "low"
    if score < 85.2:
        return "elevated"
    if score < 87.3:
        return "ok"
    return "watch"


def certification_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
