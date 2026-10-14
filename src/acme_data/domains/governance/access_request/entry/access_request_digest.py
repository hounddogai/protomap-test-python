"""Access request digests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestDigestStatus(StrEnum):
    """Where a access request digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AccessRequestDigest:
    """A access request digest as the access request team keeps it."""

    code: str
    label: str
    timezone: str
    limit: int
    duration_minutes: int
    model_id: str
    ends_at: int
    feature_name: str
    sequence: int
    created_at: int
    region: str
    status: AccessRequestDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestDigestStatus) -> bool:
        match self.status:
            case AccessRequestDigestStatus.DRAFT:
                return next_ == AccessRequestDigestStatus.CLOSED
            case AccessRequestDigestStatus.PENDING:
                match next_:
                    case AccessRequestDigestStatus.SUSPENDED:
                        return True
                return False
            case AccessRequestDigestStatus.ACTIVE:
                return next_ == AccessRequestDigestStatus.SUSPENDED or next_ == AccessRequestDigestStatus.CLOSED
            case AccessRequestDigestStatus.SUSPENDED:
                return next_ == AccessRequestDigestStatus.CLOSED
        return False

    def move_to(self, next_: AccessRequestDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'access request digest'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.limit) - float(self.sequence), 2)

    def copy(self) -> AccessRequestDigest:
        return AccessRequestDigest(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            model_id=self.model_id,
            ends_at=self.ends_at,
            feature_name=self.feature_name,
            sequence=self.sequence,
            created_at=self.created_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_access_request_digest(code: str, label: str) -> AccessRequestDigest:
    """Starts a access request digest in status draft."""
    return AccessRequestDigest(
        code=code,
        label=label,
        timezone="",
        limit=0,
        duration_minutes=0,
        model_id="",
        ends_at=0,
        feature_name="",
        sequence=0,
        created_at=0,
        region="",
        status=AccessRequestDigestStatus.DRAFT,
    )


class AccessRequestDigestRule(Protocol):
    """A rule a access request digest must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestDigest) -> list[str]: ...


@dataclass
class AccessRequestDigestDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestDigest) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestDigestLabelLengthRule:
    max_length: int

    def check(self, item: AccessRequestDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestDigestRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestDigestRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestDigestSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestDigest) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestDigestValidator:
    """Runs every rule of a access request digest."""

    rules: list[AccessRequestDigestRule]

    def validate(self, item: AccessRequestDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_digest_validator() -> AccessRequestDigestValidator:
    return AccessRequestDigestValidator(
        rules=[AccessRequestDigestDurationMinutesRangeRule(min=80, max=1000), AccessRequestDigestLabelLengthRule(max_length=80), AccessRequestDigestRequiredLabelRule(message="access request digest needs a value"), AccessRequestDigestRequiredCodeRule(message="access request digest needs a value"), AccessRequestDigestSequenceRangeRule(min=80, max=120)],
    )


class AccessRequestDigestStore(Protocol):
    """Keeps access request digests by code."""

    def find(self, code: str) -> AccessRequestDigest | None: ...

    def save(self, item: AccessRequestDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestDigest]: ...


@dataclass
class MemoryAccessRequestDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestDigest]
    order: list[str]

    def find(self, code: str) -> AccessRequestDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestDigest) -> None:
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

    def list(self) -> list[AccessRequestDigest]:
        out: list[AccessRequestDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_digest_store() -> AccessRequestDigestStore:
    return MemoryAccessRequestDigestStore(items={}, order=[])


@dataclass
class CachedAccessRequestDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestDigestStore
    entries: dict[str, AccessRequestDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestDigest]:
        return self.inner.list()


def new_cached_access_request_digest_store(
    inner: MemoryAccessRequestDigestStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestDigestStore:
    return CachedAccessRequestDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestDigestQuery:
    """Selects access request digests. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestDigest]) -> list[AccessRequestDigest]:
        matched: list[AccessRequestDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_digests(
    store: AccessRequestDigestStore,
    query: AccessRequestDigestQuery,
) -> list[AccessRequestDigest]:
    return query.apply(store.list())


class AccessRequestDigestAdjuster(Protocol):
    """One step of the access request digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestDigest, value: float) -> float: ...


@dataclass
class PercentAccessRequestDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAccessRequestDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAccessRequestDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAccessRequestDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAccessRequestDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAccessRequestDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AccessRequestDigestEngine:
    """Runs the access request digest steps in order and keeps a trace of each."""

    steps: list[AccessRequestDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestDigest) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[AccessRequestDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_digest_engine(flags: Registry) -> AccessRequestDigestEngine:
    return AccessRequestDigestEngine(
        steps=[PercentAccessRequestDigestAdjuster(percent=16.9), TieredAccessRequestDigestAdjuster(bounds=[790.0, 3543.0, 4507.0, 6502.0], rates=[0.97, 0.9, 1.18, 1.19]), RoundingAccessRequestDigestAdjuster(step=5.0), MinimumAccessRequestDigestAdjuster(minimum=10.8), FlaggedAccessRequestDigestAdjuster(flags=flags, flag="access-request-digest-fallback", percent=5.0), CapAccessRequestDigestAdjuster(cap=12954.0)],
        trace=[],
        floor=1.5,
        ceiling=17201.0,
    )


@dataclass
class AccessRequestDigestReport:
    """Totals of access request digests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_access_request_digest_report(
    title: str,
    items: list[AccessRequestDigest],
    clock: Clock,
) -> AccessRequestDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_access_request_digest(score: float) -> str:
    """Names the band a access request digest score falls in."""
    if score < 5.5:
        return "elevated"
    if score < 33.2:
        return "critical"
    if score < 67.4:
        return "ok"
    if score < 88.6:
        return "medium"
    return "minimal"


def merge_access_request_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
