"""Fallback dead letter snapshots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FallbackDeadLetterSnapshotStatus(StrEnum):
    """Where a fallback dead letter snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackDeadLetterSnapshot:
    """One fallback dead letter snapshot, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    sample_rate: float
    starts_at: int
    attempts: int
    region: str
    discount: float
    updated_at: int
    status: FallbackDeadLetterSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeadLetterSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeadLetterSnapshotStatus) -> bool:
        match self.status:
            case FallbackDeadLetterSnapshotStatus.REQUESTED:
                match next_:
                    case FallbackDeadLetterSnapshotStatus.EXPIRED:
                        return True
                return False
            case FallbackDeadLetterSnapshotStatus.GRANTED:
                match next_:
                    case FallbackDeadLetterSnapshotStatus.REVOKED | FallbackDeadLetterSnapshotStatus.EXPIRED:
                        return True
                return False
            case FallbackDeadLetterSnapshotStatus.REVOKED:
                return next_ == FallbackDeadLetterSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackDeadLetterSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dead letter snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.sample_rate + float(self.attempts), 2)

    def copy(self) -> FallbackDeadLetterSnapshot:
        return FallbackDeadLetterSnapshot(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            sample_rate=self.sample_rate,
            starts_at=self.starts_at,
            attempts=self.attempts,
            region=self.region,
            discount=self.discount,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_dead_letter_snapshot(code: str, name: str) -> FallbackDeadLetterSnapshot:
    """Starts a fallback dead letter snapshot in status requested."""
    return FallbackDeadLetterSnapshot(
        code=code,
        name=name,
        owner_id="",
        sample_rate=0.0,
        starts_at=0,
        attempts=0,
        region="",
        discount=0.0,
        updated_at=0,
        status=FallbackDeadLetterSnapshotStatus.REQUESTED,
    )


class FallbackDeadLetterSnapshotRule(Protocol):
    """A rule a fallback dead letter snapshot must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeadLetterSnapshot) -> list[str]: ...


@dataclass
class FallbackDeadLetterSnapshotRequiredCodeRule:
    message: str

    def check(self, item: FallbackDeadLetterSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterSnapshotStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDeadLetterSnapshot) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class FallbackDeadLetterSnapshotRequiredNameRule:
    message: str

    def check(self, item: FallbackDeadLetterSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterSnapshotSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDeadLetterSnapshot) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class FallbackDeadLetterSnapshotDiscountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDeadLetterSnapshot) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackDeadLetterSnapshotValidator:
    """Runs every rule of a fallback dead letter snapshot."""

    rules: list[FallbackDeadLetterSnapshotRule]

    def validate(self, item: FallbackDeadLetterSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDeadLetterSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeadLetterSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dead_letter_snapshot_validator() -> FallbackDeadLetterSnapshotValidator:
    return FallbackDeadLetterSnapshotValidator(
        rules=[FallbackDeadLetterSnapshotRequiredCodeRule(message="fallback dead letter snapshot needs an entry"), FallbackDeadLetterSnapshotStartsAtRangeRule(min=16, max=1000), FallbackDeadLetterSnapshotRequiredNameRule(message="fallback dead letter snapshot needs an entry"), FallbackDeadLetterSnapshotSampleRateRangeRule(min=9.1, max=2870.4), FallbackDeadLetterSnapshotDiscountRangeRule(min=5.3, max=4267.2)],
    )


class FallbackDeadLetterSnapshotStore(Protocol):
    """Keeps fallback dead letter snapshots by code."""

    def find(self, code: str) -> FallbackDeadLetterSnapshot | None: ...

    def save(self, item: FallbackDeadLetterSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeadLetterSnapshot]: ...


@dataclass
class MemoryFallbackDeadLetterSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeadLetterSnapshot]
    order: list[str]

    def find(self, code: str) -> FallbackDeadLetterSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeadLetterSnapshot) -> None:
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

    def list(self) -> list[FallbackDeadLetterSnapshot]:
        out: list[FallbackDeadLetterSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dead_letter_snapshot_store() -> FallbackDeadLetterSnapshotStore:
    return MemoryFallbackDeadLetterSnapshotStore(items={}, order=[])


@dataclass
class CachedFallbackDeadLetterSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeadLetterSnapshotStore
    entries: dict[str, FallbackDeadLetterSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeadLetterSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeadLetterSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeadLetterSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeadLetterSnapshot]:
        return self.inner.list()


def new_cached_fallback_dead_letter_snapshot_store(
    inner: MemoryFallbackDeadLetterSnapshotStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeadLetterSnapshotStore:
    return CachedFallbackDeadLetterSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeadLetterSnapshotQuery:
    """Selects fallback dead letter snapshots. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeadLetterSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeadLetterSnapshot]) -> list[FallbackDeadLetterSnapshot]:
        matched: list[FallbackDeadLetterSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dead_letter_snapshots(
    store: FallbackDeadLetterSnapshotStore,
    query: FallbackDeadLetterSnapshotQuery,
) -> list[FallbackDeadLetterSnapshot]:
    return query.apply(store.list())


class FallbackDeadLetterSnapshotStep(Protocol):
    """One step of the fallback dead letter snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeadLetterSnapshot, value: float) -> float: ...


@dataclass
class CapFallbackDeadLetterSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDeadLetterSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackDeadLetterSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDeadLetterSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackDeadLetterSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackDeadLetterSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionFallbackDeadLetterSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: FallbackDeadLetterSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackDeadLetterSnapshotEngine:
    """Runs the fallback dead letter snapshot steps in order and keeps a trace of each."""

    steps: list[FallbackDeadLetterSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackDeadLetterSnapshot) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackDeadLetterSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_dead_letter_snapshot_engine(flags: Registry) -> FallbackDeadLetterSnapshotEngine:
    return FallbackDeadLetterSnapshotEngine(
        steps=[CapFallbackDeadLetterSnapshotAdjuster(cap=29033.0), FlaggedFallbackDeadLetterSnapshotAdjuster(flags=flags, flag="fallback-dead-letter-snapshot-lenient", percent=-5.9), PercentFallbackDeadLetterSnapshotAdjuster(percent=15.0), RegionFallbackDeadLetterSnapshotAdjuster(factors={"central": 1.23, "retail": 0.78, "north": 0.85})],
        trace=[],
        floor=0.5,
        ceiling=69568.8,
    )


@dataclass
class FallbackDeadLetterSnapshotView:
    """How screens and exports show a fallback dead letter snapshot."""

    code: str
    name: str
    owner_id: str
    sample_rate_text: str
    starts_at_text: str
    attempts: str
    region: str
    discount_text: str
    updated_at: str
    status_label: str


def to_fallback_dead_letter_snapshot_view(item: FallbackDeadLetterSnapshot) -> FallbackDeadLetterSnapshotView:
    return FallbackDeadLetterSnapshotView(
        code=item.code,
        name=item.name,
        owner_id=item.owner_id,
        sample_rate_text=format(item.sample_rate, ".2f"),
        starts_at_text=str(item.starts_at),
        attempts=str(item.attempts),
        region=truncate(item.region, 64),
        discount_text=format(item.discount, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_dead_letter_snapshot_views(
    items: list[FallbackDeadLetterSnapshot],
) -> list[FallbackDeadLetterSnapshotView]:
    views: list[FallbackDeadLetterSnapshotView] = []
    for item in items:
        views.append(to_fallback_dead_letter_snapshot_view(item))
    return views


def sum_fallback_dead_letter_snapshot_view(view: FallbackDeadLetterSnapshotView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_starts_at = int(view.starts_at_text)
    parsed_attempts = int(view.attempts)
    return parsed_sample_rate + float(parsed_starts_at) + float(parsed_attempts)


def fallback_dead_letter_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_fallback_dead_letter_snapshot_code(code: str) -> str:
    """Puts a fallback dead letter snapshot code in its canonical FDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDLS-"):
        return clean
    return f"FDLS-{clean.replace(' ', '-')}"


def merge_fallback_dead_letter_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_dead_letter_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
