"""Lenient guardrail segments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LenientGuardrailSegmentStatus(StrEnum):
    """Where a lenient guardrail segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientGuardrailSegment:
    """One lenient guardrail segment, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    attributes: dict[str, str]
    minimum: float
    null_ratio: float
    locale: str
    region: str
    approved: bool
    status: LenientGuardrailSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGuardrailSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientGuardrailSegmentStatus) -> bool:
        match self.status:
            case LenientGuardrailSegmentStatus.CREATED:
                return next_ == LenientGuardrailSegmentStatus.VALIDATED or next_ == LenientGuardrailSegmentStatus.PUBLISHED
            case LenientGuardrailSegmentStatus.VALIDATED:
                match next_:
                    case LenientGuardrailSegmentStatus.PUBLISHED:
                        return True
                return False
            case LenientGuardrailSegmentStatus.PUBLISHED:
                match next_:
                    case LenientGuardrailSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGuardrailSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient guardrail segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.null_ratio - float(self.retries), 2)

    def copy(self) -> LenientGuardrailSegment:
        return LenientGuardrailSegment(
            code=self.code,
            label=self.label,
            retries=self.retries,
            attributes=self.attributes,
            minimum=self.minimum,
            null_ratio=self.null_ratio,
            locale=self.locale,
            region=self.region,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_guardrail_segment(code: str, label: str) -> LenientGuardrailSegment:
    """Starts a lenient guardrail segment in status created."""
    return LenientGuardrailSegment(
        code=code,
        label=label,
        retries=0,
        attributes={},
        minimum=0.0,
        null_ratio=0.0,
        locale="",
        region="",
        approved=False,
        status=LenientGuardrailSegmentStatus.CREATED,
    )


class LenientGuardrailSegmentRule(Protocol):
    """A rule a lenient guardrail segment must pass. Check returns its problems, or none."""

    def check(self, item: LenientGuardrailSegment) -> list[str]: ...


@dataclass
class LenientGuardrailSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientGuardrailSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class LenientGuardrailSegmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailSegmentRequiredRegionRule:
    message: str

    def check(self, item: LenientGuardrailSegment) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailSegmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientGuardrailSegment) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class LenientGuardrailSegmentValidator:
    """Runs every rule of a lenient guardrail segment."""

    rules: list[LenientGuardrailSegmentRule]

    def validate(self, item: LenientGuardrailSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGuardrailSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGuardrailSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_guardrail_segment_validator() -> LenientGuardrailSegmentValidator:
    return LenientGuardrailSegmentValidator(
        rules=[LenientGuardrailSegmentAllowedCodeRule(allowed=["regional"]), LenientGuardrailSegmentCodeLengthRule(max_length=3600), LenientGuardrailSegmentRequiredRegionRule(message="lenient guardrail segment needs an entry"), LenientGuardrailSegmentNullRatioRangeRule(min=7.0, max=487.7)],
    )


class LenientGuardrailSegmentStore(Protocol):
    """Keeps lenient guardrail segments by code."""

    def find(self, code: str) -> LenientGuardrailSegment | None: ...

    def save(self, item: LenientGuardrailSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGuardrailSegment]: ...


@dataclass
class MemoryLenientGuardrailSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGuardrailSegment]
    order: list[str]

    def find(self, code: str) -> LenientGuardrailSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGuardrailSegment) -> None:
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

    def list(self) -> list[LenientGuardrailSegment]:
        out: list[LenientGuardrailSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_guardrail_segment_store() -> LenientGuardrailSegmentStore:
    return MemoryLenientGuardrailSegmentStore(items={}, order=[])


@dataclass
class CachedLenientGuardrailSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGuardrailSegmentStore
    entries: dict[str, LenientGuardrailSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGuardrailSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGuardrailSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGuardrailSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGuardrailSegment]:
        return self.inner.list()


def new_cached_lenient_guardrail_segment_store(
    inner: MemoryLenientGuardrailSegmentStore,
    ttl: int,
    clock: Clock,
) -> LenientGuardrailSegmentStore:
    return CachedLenientGuardrailSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGuardrailSegmentQuery:
    """Selects lenient guardrail segments. Empty fields match all."""

    locale: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGuardrailSegment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGuardrailSegment]) -> list[LenientGuardrailSegment]:
        matched: list[LenientGuardrailSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_guardrail_segments(
    store: LenientGuardrailSegmentStore,
    query: LenientGuardrailSegmentQuery,
) -> list[LenientGuardrailSegment]:
    return query.apply(store.list())


class LenientGuardrailSegmentModifier(Protocol):
    """One step of the lenient guardrail segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGuardrailSegment, value: float) -> float: ...


@dataclass
class CapLenientGuardrailSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientGuardrailSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientGuardrailSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientGuardrailSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientGuardrailSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientGuardrailSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLenientGuardrailSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientGuardrailSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleLenientGuardrailSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LenientGuardrailSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientGuardrailSegmentEngine:
    """Runs the lenient guardrail segment steps in order and keeps a trace of each."""

    steps: list[LenientGuardrailSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientGuardrailSegment) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LenientGuardrailSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_guardrail_segment_engine() -> LenientGuardrailSegmentEngine:
    return LenientGuardrailSegmentEngine(
        steps=[CapLenientGuardrailSegmentAdjuster(cap=3300.0), TieredLenientGuardrailSegmentAdjuster(bounds=[587.0, 8358.0, 9088.0], rates=[1.1, 1.17, 1.06]), MinimumLenientGuardrailSegmentAdjuster(minimum=19.0), RoundingLenientGuardrailSegmentAdjuster(step=0.1), LocaleLenientGuardrailSegmentAdjuster(factors={"online": 0.99})],
        trace=[],
        floor=1.2,
        ceiling=72574.8,
    )


def lenient_guardrail_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def lenient_guardrail_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
