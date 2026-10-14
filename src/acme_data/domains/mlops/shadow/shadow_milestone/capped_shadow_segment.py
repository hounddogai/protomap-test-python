"""Capped shadow segments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedShadowSegmentStatus(StrEnum):
    """Where a capped shadow segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedShadowSegment:
    """A capped shadow segment as the shadow team keeps it."""

    code: str
    name: str
    discount: float
    channel: str
    dataset_id: str
    active: bool
    contact_email: str
    source: str
    status: CappedShadowSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedShadowSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedShadowSegmentStatus) -> bool:
        match self.status:
            case CappedShadowSegmentStatus.OPEN:
                match next_:
                    case CappedShadowSegmentStatus.ARCHIVED:
                        return True
                return False
            case CappedShadowSegmentStatus.IN_REVIEW:
                match next_:
                    case CappedShadowSegmentStatus.ARCHIVED:
                        return True
                return False
            case CappedShadowSegmentStatus.RESOLVED:
                return next_ == CappedShadowSegmentStatus.ARCHIVED
            case CappedShadowSegmentStatus.REOPENED:
                return next_ == CappedShadowSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedShadowSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped shadow segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> CappedShadowSegment:
        return CappedShadowSegment(
            code=self.code,
            name=self.name,
            discount=self.discount,
            channel=self.channel,
            dataset_id=self.dataset_id,
            active=self.active,
            contact_email=self.contact_email,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_shadow_segment(code: str, name: str) -> CappedShadowSegment:
    """Starts a capped shadow segment in status open."""
    return CappedShadowSegment(
        code=code,
        name=name,
        discount=0.0,
        channel="",
        dataset_id="",
        active=False,
        contact_email="",
        source="",
        status=CappedShadowSegmentStatus.OPEN,
    )


class CappedShadowSegmentRule(Protocol):
    """A rule a capped shadow segment must pass. Check returns its problems, or none."""

    def check(self, item: CappedShadowSegment) -> list[str]: ...


@dataclass
class CappedShadowSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: CappedShadowSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class CappedShadowSegmentRequiredCodeRule:
    message: str

    def check(self, item: CappedShadowSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedShadowSegmentChannelLengthRule:
    max_length: int

    def check(self, item: CappedShadowSegment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedShadowSegmentRequiredChannelRule:
    message: str

    def check(self, item: CappedShadowSegment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedShadowSegmentCodeLengthRule:
    max_length: int

    def check(self, item: CappedShadowSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedShadowSegmentRequiredNameRule:
    message: str

    def check(self, item: CappedShadowSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedShadowSegmentValidator:
    """Runs every rule of a capped shadow segment."""

    rules: list[CappedShadowSegmentRule]

    def validate(self, item: CappedShadowSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedShadowSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedShadowSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_shadow_segment_validator() -> CappedShadowSegmentValidator:
    return CappedShadowSegmentValidator(
        rules=[CappedShadowSegmentAllowedNameRule(allowed=["seasonal"]), CappedShadowSegmentRequiredCodeRule(message="capped shadow segment needs an entry"), CappedShadowSegmentChannelLengthRule(max_length=1000), CappedShadowSegmentRequiredChannelRule(message="capped shadow segment needs an entry"), CappedShadowSegmentCodeLengthRule(max_length=255), CappedShadowSegmentRequiredNameRule(message="capped shadow segment needs this field")],
    )


class CappedShadowSegmentStore(Protocol):
    """Keeps capped shadow segments by code."""

    def find(self, code: str) -> CappedShadowSegment | None: ...

    def save(self, item: CappedShadowSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedShadowSegment]: ...


@dataclass
class MemoryCappedShadowSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedShadowSegment]
    order: list[str]

    def find(self, code: str) -> CappedShadowSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedShadowSegment) -> None:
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

    def list(self) -> list[CappedShadowSegment]:
        out: list[CappedShadowSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_shadow_segment_store() -> CappedShadowSegmentStore:
    return MemoryCappedShadowSegmentStore(items={}, order=[])


@dataclass
class CachedCappedShadowSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedShadowSegmentStore
    entries: dict[str, CappedShadowSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedShadowSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedShadowSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedShadowSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedShadowSegment]:
        return self.inner.list()


def new_cached_capped_shadow_segment_store(
    inner: MemoryCappedShadowSegmentStore,
    ttl: int,
    clock: Clock,
) -> CappedShadowSegmentStore:
    return CachedCappedShadowSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedShadowSegmentQuery:
    """Selects capped shadow segments. Empty fields match all."""

    channel: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedShadowSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedShadowSegment]) -> list[CappedShadowSegment]:
        matched: list[CappedShadowSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_shadow_segments(
    store: CappedShadowSegmentStore,
    query: CappedShadowSegmentQuery,
) -> list[CappedShadowSegment]:
    return query.apply(store.list())


class CappedShadowSegmentModifier(Protocol):
    """One step of the capped shadow segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedShadowSegment, value: float) -> float: ...


@dataclass
class CappedShadowSegmentDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: CappedShadowSegment, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class PercentCappedShadowSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedShadowSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedShadowSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedShadowSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedShadowSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedShadowSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelCappedShadowSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CappedShadowSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedShadowSegmentEngine:
    """Runs the capped shadow segment steps in order and keeps a trace of each."""

    steps: list[CappedShadowSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedShadowSegment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[CappedShadowSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_shadow_segment_engine(flags: Registry) -> CappedShadowSegmentEngine:
    return CappedShadowSegmentEngine(
        steps=[CappedShadowSegmentDiscountOffsetAdjuster(weight=1.36), PercentCappedShadowSegmentAdjuster(percent=0.5), FlaggedCappedShadowSegmentAdjuster(flags=flags, flag="capped-shadow-segment-primary", percent=5.8), RoundingCappedShadowSegmentAdjuster(step=0.25), ChannelCappedShadowSegmentAdjuster(factors={"central": 1.03})],
        trace=[],
        floor=2.5,
        ceiling=10059.6,
    )


@dataclass
class CappedShadowSegmentCoordinator:
    """Moves capped shadow segments through their life cycle and keeps a journal of what it did."""

    store: CappedShadowSegmentStore
    validator: CappedShadowSegmentValidator
    clock: Clock
    journal: list[str]
    engine: CappedShadowSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedShadowSegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedShadowSegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_shadow_segment_coordinator(
    store: CappedShadowSegmentStore,
    clock: Clock,
    flags: Registry,
) -> CappedShadowSegmentCoordinator:
    return CappedShadowSegmentCoordinator(
        store=store,
        validator=default_capped_shadow_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_shadow_segment_engine(flags),
    )


def capped_shadow_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9673.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9673.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_shadow_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_capped_shadow_segment(score: float) -> str:
    """Names the band a capped shadow segment score falls in."""
    if score < 4.7:
        return "watch"
    if score < 68.3:
        return "ok"
    return "low"


def normalize_capped_shadow_segment_code(code: str) -> str:
    """Puts a capped shadow segment code in its canonical CSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSS-"):
        return clean
    return f"CSS-{clean.replace(' ', '-')}"
