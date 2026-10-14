"""Consumer lag profiles: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.exception.topic_assignment import (
    TopicAssignment,
    normalize_topic_assignment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagProfileStatus(StrEnum):
    """Where a consumer lag profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagProfile:
    """A consumer lag profile. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    approved: bool
    segment: str
    checksum: str
    pinned: bool
    batch_size: int
    status: ConsumerLagProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagProfileStatus) -> bool:
        match self.status:
            case ConsumerLagProfileStatus.DRAFT:
                return next_ == ConsumerLagProfileStatus.SUSPENDED
            case ConsumerLagProfileStatus.PENDING:
                match next_:
                    case ConsumerLagProfileStatus.ACTIVE | ConsumerLagProfileStatus.CLOSED:
                        return True
                return False
            case ConsumerLagProfileStatus.ACTIVE:
                match next_:
                    case ConsumerLagProfileStatus.SUSPENDED | ConsumerLagProfileStatus.CLOSED:
                        return True
                return False
            case ConsumerLagProfileStatus.SUSPENDED:
                match next_:
                    case ConsumerLagProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consumer lag profile'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) * float(self.quantity), 2)

    def copy(self) -> ConsumerLagProfile:
        return ConsumerLagProfile(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            approved=self.approved,
            segment=self.segment,
            checksum=self.checksum,
            pinned=self.pinned,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consumer_lag_profile(code: str, title: str) -> ConsumerLagProfile:
    """Starts a consumer lag profile in status draft."""
    return ConsumerLagProfile(
        code=code,
        title=title,
        quantity=0,
        approved=False,
        segment="",
        checksum="",
        pinned=False,
        batch_size=0,
        status=ConsumerLagProfileStatus.DRAFT,
    )


class ConsumerLagProfileRule(Protocol):
    """A rule a consumer lag profile must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagProfile) -> list[str]: ...


@dataclass
class ConsumerLagProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ConsumerLagProfileCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagProfileCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagProfileApprovedGuardRule:
    limit: int

    def check(self, item: ConsumerLagProfile) -> list[str]:
        if item.approved and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while approved"]
        return []


@dataclass
class ConsumerLagProfileBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagProfile) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagProfileQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagProfile) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagProfileValidator:
    """Runs every rule of a consumer lag profile."""

    rules: list[ConsumerLagProfileRule]

    def validate(self, item: ConsumerLagProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_profile_validator() -> ConsumerLagProfileValidator:
    return ConsumerLagProfileValidator(
        rules=[ConsumerLagProfileAllowedCodeRule(allowed=["default", "global", "batched"]), ConsumerLagProfileCodePrefixRule(prefix="REF"), ConsumerLagProfileCodeLengthRule(max_length=80), ConsumerLagProfileApprovedGuardRule(limit=255), ConsumerLagProfileBatchSizeRangeRule(min=32, max=120), ConsumerLagProfileQuantityRangeRule(min=16, max=64)],
    )


class ConsumerLagProfileStore(Protocol):
    """Keeps consumer lag profiles by code."""

    def find(self, code: str) -> ConsumerLagProfile | None: ...

    def save(self, item: ConsumerLagProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagProfile]: ...


@dataclass
class MemoryConsumerLagProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagProfile]
    order: list[str]

    def find(self, code: str) -> ConsumerLagProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagProfile) -> None:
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

    def list(self) -> list[ConsumerLagProfile]:
        out: list[ConsumerLagProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_profile_store() -> ConsumerLagProfileStore:
    return MemoryConsumerLagProfileStore(items={}, order=[])


@dataclass
class CachedConsumerLagProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagProfileStore
    entries: dict[str, ConsumerLagProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagProfile]:
        return self.inner.list()


def new_cached_consumer_lag_profile_store(
    inner: MemoryConsumerLagProfileStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagProfileStore:
    return CachedConsumerLagProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagProfileQuery:
    """Selects consumer lag profiles. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagProfile]) -> list[ConsumerLagProfile]:
        matched: list[ConsumerLagProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_profiles(
    store: ConsumerLagProfileStore,
    query: ConsumerLagProfileQuery,
) -> list[ConsumerLagProfile]:
    return query.apply(store.list())


class ConsumerLagProfileStep(Protocol):
    """One step of the consumer lag profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagProfile, value: float) -> float: ...


@dataclass
class ConsumerLagProfileQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ConsumerLagProfile, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentConsumerLagProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsumerLagProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedConsumerLagProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsumerLagProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentConsumerLagProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ConsumerLagProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagProfileEngine:
    """Runs the consumer lag profile steps in order and keeps a trace of each."""

    steps: list[ConsumerLagProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagProfile) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_profile_engine(flags: Registry) -> ConsumerLagProfileEngine:
    return ConsumerLagProfileEngine(
        steps=[ConsumerLagProfileQuantityOffsetAdjuster(weight=0.84), PercentConsumerLagProfileAdjuster(percent=19.3), MinimumConsumerLagProfileAdjuster(minimum=5.6), FlaggedConsumerLagProfileAdjuster(flags=flags, flag="consumer-lag-profile-scheduled", percent=-2.3), RoundingConsumerLagProfileAdjuster(step=0.5), SegmentConsumerLagProfileAdjuster(factors={"east": 1.3, "south": 1.19, "north": 0.99})],
        trace=[],
        floor=0.9,
        ceiling=31804.1,
    )


@dataclass
class ConsumerLagProfileReport:
    """Totals of consumer lag profiles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_consumer_lag_profile_report(
    title: str,
    items: list[ConsumerLagProfile],
    clock: Clock,
) -> ConsumerLagProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_consumer_lag_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def consumer_lag_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_consumer_lag_profile(score: float) -> str:
    """Names the band a consumer lag profile score falls in."""
    if score < 41.2:
        return "elevated"
    if score < 70.8:
        return "high"
    if score < 71.9:
        return "low"
    if score < 86.2:
        return "watch"
    return "medium"


def normalize_consumer_lag_profile_code(code: str) -> str:
    """Puts a consumer lag profile code in its canonical CLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLP-"):
        return clean
    return f"CLP-{clean.replace(' ', '-')}"


def summarize_topic_assignments_for_profile(items: list[TopicAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_consumer_lag_profiles_from_assignment(items: list[TopicAssignment]) -> list[ConsumerLagProfile]:
    out: list[ConsumerLagProfile] = []
    for item in items:
        derived = new_consumer_lag_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_consumer_lag_profile(item: ConsumerLagProfile) -> str:
    return normalize_topic_assignment_code(item.code)
