"""Lenient replay summaries: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientReplaySummaryStatus(StrEnum):
    """Where a lenient replay summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientReplaySummary:
    """One lenient replay summary, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    attributes: dict[str, str]
    capacity: int
    description: str
    contact_email: str
    attempts: int
    rate: float
    active: bool
    status: LenientReplaySummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientReplaySummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientReplaySummaryStatus) -> bool:
        match self.status:
            case LenientReplaySummaryStatus.DRAFT:
                return next_ == LenientReplaySummaryStatus.CLOSED
            case LenientReplaySummaryStatus.PENDING:
                match next_:
                    case LenientReplaySummaryStatus.ACTIVE | LenientReplaySummaryStatus.CLOSED:
                        return True
                return False
            case LenientReplaySummaryStatus.ACTIVE:
                match next_:
                    case LenientReplaySummaryStatus.SUSPENDED | LenientReplaySummaryStatus.CLOSED:
                        return True
                return False
            case LenientReplaySummaryStatus.SUSPENDED:
                return next_ == LenientReplaySummaryStatus.CLOSED
        return False

    def move_to(self, next_: LenientReplaySummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient replay summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient replay summary'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.capacity) - self.rate, 2)

    def copy(self) -> LenientReplaySummary:
        return LenientReplaySummary(
            code=self.code,
            title=self.title,
            source=self.source,
            attributes=self.attributes,
            capacity=self.capacity,
            description=self.description,
            contact_email=self.contact_email,
            attempts=self.attempts,
            rate=self.rate,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_replay_summary(code: str, title: str) -> LenientReplaySummary:
    """Starts a lenient replay summary in status draft."""
    return LenientReplaySummary(
        code=code,
        title=title,
        source="",
        attributes={},
        capacity=0,
        description="",
        contact_email="",
        attempts=0,
        rate=0.0,
        active=False,
        status=LenientReplaySummaryStatus.DRAFT,
    )


class LenientReplaySummaryRule(Protocol):
    """A rule a lenient replay summary must pass. Check returns its problems, or none."""

    def check(self, item: LenientReplaySummary) -> list[str]: ...


@dataclass
class LenientReplaySummarySourceLengthRule:
    max_length: int

    def check(self, item: LenientReplaySummary) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientReplaySummaryRequiredTitleRule:
    message: str

    def check(self, item: LenientReplaySummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientReplaySummaryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientReplaySummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class LenientReplaySummaryRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientReplaySummary) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientReplaySummaryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LenientReplaySummary) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientReplaySummaryValidator:
    """Runs every rule of a lenient replay summary."""

    rules: list[LenientReplaySummaryRule]

    def validate(self, item: LenientReplaySummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientReplaySummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientReplaySummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_replay_summary_validator() -> LenientReplaySummaryValidator:
    return LenientReplaySummaryValidator(
        rules=[LenientReplaySummarySourceLengthRule(max_length=3600), LenientReplaySummaryRequiredTitleRule(message="lenient replay summary needs an entry"), LenientReplaySummaryAllowedTitleRule(allowed=["seasonal"]), LenientReplaySummaryRateRangeRule(min=9.8, max=3012.5), LenientReplaySummaryCapacityRangeRule(min=32, max=3600)],
    )


class LenientReplaySummaryStore(Protocol):
    """Keeps lenient replay summaries by code."""

    def find(self, code: str) -> LenientReplaySummary | None: ...

    def save(self, item: LenientReplaySummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientReplaySummary]: ...


@dataclass
class MemoryLenientReplaySummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientReplaySummary]
    order: list[str]

    def find(self, code: str) -> LenientReplaySummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientReplaySummary) -> None:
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

    def list(self) -> list[LenientReplaySummary]:
        out: list[LenientReplaySummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_replay_summary_store() -> LenientReplaySummaryStore:
    return MemoryLenientReplaySummaryStore(items={}, order=[])


@dataclass
class CachedLenientReplaySummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientReplaySummaryStore
    entries: dict[str, LenientReplaySummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientReplaySummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientReplaySummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientReplaySummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientReplaySummary]:
        return self.inner.list()


def new_cached_lenient_replay_summary_store(
    inner: MemoryLenientReplaySummaryStore,
    ttl: int,
    clock: Clock,
) -> LenientReplaySummaryStore:
    return CachedLenientReplaySummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientReplaySummaryQuery:
    """Selects lenient replay summaries. Empty fields match all."""

    source: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientReplaySummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientReplaySummary]) -> list[LenientReplaySummary]:
        matched: list[LenientReplaySummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_replay_summaries(
    store: LenientReplaySummaryStore,
    query: LenientReplaySummaryQuery,
) -> list[LenientReplaySummary]:
    return query.apply(store.list())


class LenientReplaySummaryAdjuster(Protocol):
    """One step of the lenient replay summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientReplaySummary, value: float) -> float: ...


@dataclass
class PercentLenientReplaySummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientReplaySummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceLenientReplaySummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: LenientReplaySummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientReplaySummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientReplaySummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientReplaySummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientReplaySummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientReplaySummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientReplaySummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientReplaySummaryCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: LenientReplaySummary, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class LenientReplaySummaryEngine:
    """Runs the lenient replay summary steps in order and keeps a trace of each."""

    steps: list[LenientReplaySummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientReplaySummary) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientReplaySummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_replay_summary_engine(flags: Registry) -> LenientReplaySummaryEngine:
    return LenientReplaySummaryEngine(
        steps=[PercentLenientReplaySummaryAdjuster(percent=9.0), SourceLenientReplaySummaryAdjuster(factors={"online": 0.94, "east": 0.9, "retail": 0.71}), CapLenientReplaySummaryAdjuster(cap=2928.0), FlaggedLenientReplaySummaryAdjuster(flags=flags, flag="lenient-replay-summary-fallback", percent=1.7), MinimumLenientReplaySummaryAdjuster(minimum=15.0), LenientReplaySummaryCapacityOffsetAdjuster(weight=0.26)],
        trace=[],
        floor=4.8,
        ceiling=17715.9,
    )


def probe_lenient_replay_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-replay-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_replay_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
