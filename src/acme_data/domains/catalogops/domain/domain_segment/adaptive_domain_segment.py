"""Adaptive domain segments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveDomainSegmentStatus(StrEnum):
    """Where a adaptive domain segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveDomainSegment:
    """The record of a adaptive domain segment and its current status."""

    code: str
    title: str
    revision: int
    watermark: int
    sequence: int
    attempts: int
    status: AdaptiveDomainSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDomainSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDomainSegmentStatus) -> bool:
        match self.status:
            case AdaptiveDomainSegmentStatus.PROPOSED:
                return next_ == AdaptiveDomainSegmentStatus.REJECTED
            case AdaptiveDomainSegmentStatus.APPROVED:
                match next_:
                    case AdaptiveDomainSegmentStatus.REJECTED:
                        return True
                return False
            case AdaptiveDomainSegmentStatus.REJECTED:
                return next_ == AdaptiveDomainSegmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveDomainSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive domain segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'adaptive domain segment'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.attempts) * float(self.revision), 2)

    def copy(self) -> AdaptiveDomainSegment:
        return AdaptiveDomainSegment(
            code=self.code,
            title=self.title,
            revision=self.revision,
            watermark=self.watermark,
            sequence=self.sequence,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_domain_segment(code: str, title: str) -> AdaptiveDomainSegment:
    """Starts a adaptive domain segment in status proposed."""
    return AdaptiveDomainSegment(
        code=code,
        title=title,
        revision=0,
        watermark=0,
        sequence=0,
        attempts=0,
        status=AdaptiveDomainSegmentStatus.PROPOSED,
    )


class AdaptiveDomainSegmentRule(Protocol):
    """A rule a adaptive domain segment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDomainSegment) -> list[str]: ...


@dataclass
class AdaptiveDomainSegmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainSegment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDomainSegmentWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainSegment) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDomainSegmentTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainSegmentRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveDomainSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainSegmentRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveDomainSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveDomainSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class AdaptiveDomainSegmentValidator:
    """Runs every rule of a adaptive domain segment."""

    rules: list[AdaptiveDomainSegmentRule]

    def validate(self, item: AdaptiveDomainSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDomainSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDomainSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_domain_segment_validator() -> AdaptiveDomainSegmentValidator:
    return AdaptiveDomainSegmentValidator(
        rules=[AdaptiveDomainSegmentRevisionRangeRule(min=80, max=255), AdaptiveDomainSegmentWatermarkRangeRule(min=64, max=64), AdaptiveDomainSegmentTitleLengthRule(max_length=16), AdaptiveDomainSegmentRequiredTitleRule(message="adaptive domain segment needs an entry"), AdaptiveDomainSegmentRequiredCodeRule(message="adaptive domain segment needs this field"), AdaptiveDomainSegmentAllowedCodeRule(allowed=[])],
    )


class AdaptiveDomainSegmentStore(Protocol):
    """Keeps adaptive domain segments by code."""

    def find(self, code: str) -> AdaptiveDomainSegment | None: ...

    def save(self, item: AdaptiveDomainSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDomainSegment]: ...


@dataclass
class MemoryAdaptiveDomainSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDomainSegment]
    order: list[str]

    def find(self, code: str) -> AdaptiveDomainSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDomainSegment) -> None:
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

    def list(self) -> list[AdaptiveDomainSegment]:
        out: list[AdaptiveDomainSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_domain_segment_store() -> AdaptiveDomainSegmentStore:
    return MemoryAdaptiveDomainSegmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveDomainSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDomainSegmentStore
    entries: dict[str, AdaptiveDomainSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDomainSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDomainSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDomainSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDomainSegment]:
        return self.inner.list()


def new_cached_adaptive_domain_segment_store(
    inner: MemoryAdaptiveDomainSegmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDomainSegmentStore:
    return CachedAdaptiveDomainSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDomainSegmentQuery:
    """Selects adaptive domain segments. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDomainSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDomainSegment]) -> list[AdaptiveDomainSegment]:
        matched: list[AdaptiveDomainSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_domain_segments(
    store: AdaptiveDomainSegmentStore,
    query: AdaptiveDomainSegmentQuery,
) -> list[AdaptiveDomainSegment]:
    return query.apply(store.list())


class AdaptiveDomainSegmentAdjuster(Protocol):
    """One step of the adaptive domain segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDomainSegment, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveDomainSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDomainSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveDomainSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDomainSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveDomainSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDomainSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveDomainSegmentEngine:
    """Runs the adaptive domain segment steps in order and keeps a trace of each."""

    steps: list[AdaptiveDomainSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveDomainSegment) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDomainSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_domain_segment_engine(flags: Registry) -> AdaptiveDomainSegmentEngine:
    return AdaptiveDomainSegmentEngine(
        steps=[FlaggedAdaptiveDomainSegmentAdjuster(flags=flags, flag="adaptive-domain-segment-regional", percent=2.4), RoundingAdaptiveDomainSegmentAdjuster(step=0.25), CapAdaptiveDomainSegmentAdjuster(cap=37274.0)],
        trace=[],
        floor=3.3,
        ceiling=75284.3,
    )


def normalize_adaptive_domain_segment_code(code: str) -> str:
    """Puts a adaptive domain segment code in its canonical ADS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ADS-"):
        return clean
    return f"ADS-{clean.replace(' ', '-')}"


def adaptive_domain_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19591.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19591.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_domain_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-domain-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_domain_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
