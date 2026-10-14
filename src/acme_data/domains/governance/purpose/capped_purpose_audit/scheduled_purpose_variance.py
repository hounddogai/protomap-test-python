"""Scheduled purpose variances: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledPurposeVarianceStatus(StrEnum):
    """Where a scheduled purpose variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledPurposeVariance:
    """The record of a scheduled purpose variance and its current status."""

    code: str
    title: str
    updated_at: int
    tags: list[str]
    quantity: int
    ends_at: int
    status: ScheduledPurposeVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledPurposeVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledPurposeVarianceStatus) -> bool:
        match self.status:
            case ScheduledPurposeVarianceStatus.PROPOSED:
                match next_:
                    case ScheduledPurposeVarianceStatus.REJECTED | ScheduledPurposeVarianceStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledPurposeVarianceStatus.APPROVED:
                match next_:
                    case ScheduledPurposeVarianceStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledPurposeVarianceStatus.REJECTED:
                return next_ == ScheduledPurposeVarianceStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledPurposeVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled purpose variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.ends_at) * float(self.updated_at), 2)

    def copy(self) -> ScheduledPurposeVariance:
        return ScheduledPurposeVariance(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            tags=self.tags,
            quantity=self.quantity,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_purpose_variance(code: str, title: str) -> ScheduledPurposeVariance:
    """Starts a scheduled purpose variance in status proposed."""
    return ScheduledPurposeVariance(
        code=code,
        title=title,
        updated_at=0,
        tags=[],
        quantity=0,
        ends_at=0,
        status=ScheduledPurposeVarianceStatus.PROPOSED,
    )


class ScheduledPurposeVarianceRule(Protocol):
    """A rule a scheduled purpose variance must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledPurposeVariance) -> list[str]: ...


@dataclass
class ScheduledPurposeVarianceRequiredTitleRule:
    message: str

    def check(self, item: ScheduledPurposeVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledPurposeVarianceTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledPurposeVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledPurposeVarianceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledPurposeVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class ScheduledPurposeVarianceEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledPurposeVariance) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledPurposeVarianceValidator:
    """Runs every rule of a scheduled purpose variance."""

    rules: list[ScheduledPurposeVarianceRule]

    def validate(self, item: ScheduledPurposeVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledPurposeVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledPurposeVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_purpose_variance_validator() -> ScheduledPurposeVarianceValidator:
    return ScheduledPurposeVarianceValidator(
        rules=[ScheduledPurposeVarianceRequiredTitleRule(message="scheduled purpose variance needs this field"), ScheduledPurposeVarianceTitleLengthRule(max_length=86400), ScheduledPurposeVarianceAllowedTitleRule(allowed=["regional", "manual"]), ScheduledPurposeVarianceEndsAtRangeRule(min=16, max=86400)],
    )


class ScheduledPurposeVarianceStore(Protocol):
    """Keeps scheduled purpose variances by code."""

    def find(self, code: str) -> ScheduledPurposeVariance | None: ...

    def save(self, item: ScheduledPurposeVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledPurposeVariance]: ...


@dataclass
class MemoryScheduledPurposeVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledPurposeVariance]
    order: list[str]

    def find(self, code: str) -> ScheduledPurposeVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledPurposeVariance) -> None:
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

    def list(self) -> list[ScheduledPurposeVariance]:
        out: list[ScheduledPurposeVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_purpose_variance_store() -> ScheduledPurposeVarianceStore:
    return MemoryScheduledPurposeVarianceStore(items={}, order=[])


@dataclass
class CachedScheduledPurposeVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledPurposeVarianceStore
    entries: dict[str, ScheduledPurposeVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledPurposeVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledPurposeVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledPurposeVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledPurposeVariance]:
        return self.inner.list()


def new_cached_scheduled_purpose_variance_store(
    inner: MemoryScheduledPurposeVarianceStore,
    ttl: int,
    clock: Clock,
) -> ScheduledPurposeVarianceStore:
    return CachedScheduledPurposeVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledPurposeVarianceQuery:
    """Selects scheduled purpose variances. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledPurposeVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledPurposeVariance]) -> list[ScheduledPurposeVariance]:
        matched: list[ScheduledPurposeVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_purpose_variances(
    store: ScheduledPurposeVarianceStore,
    query: ScheduledPurposeVarianceQuery,
) -> list[ScheduledPurposeVariance]:
    return query.apply(store.list())


class ScheduledPurposeVarianceAdjuster(Protocol):
    """One step of the scheduled purpose variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledPurposeVariance, value: float) -> float: ...


@dataclass
class CapScheduledPurposeVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledPurposeVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentScheduledPurposeVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledPurposeVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledPurposeVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledPurposeVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledPurposeVarianceUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ScheduledPurposeVariance, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TitleScheduledPurposeVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledPurposeVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledPurposeVarianceEngine:
    """Runs the scheduled purpose variance steps in order and keeps a trace of each."""

    steps: list[ScheduledPurposeVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledPurposeVariance) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ScheduledPurposeVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_purpose_variance_engine(flags: Registry) -> ScheduledPurposeVarianceEngine:
    return ScheduledPurposeVarianceEngine(
        steps=[CapScheduledPurposeVarianceAdjuster(cap=14376.0), PercentScheduledPurposeVarianceAdjuster(percent=3.7), FlaggedScheduledPurposeVarianceAdjuster(flags=flags, flag="scheduled-purpose-variance-seasonal", percent=3.1), ScheduledPurposeVarianceUpdatedAtOffsetAdjuster(weight=1.79), TitleScheduledPurposeVarianceAdjuster(factors={"west": 0.72, "online": 1.23, "central": 1.17})],
        trace=[],
        floor=3.6,
        ceiling=20147.8,
    )


@dataclass
class ScheduledPurposeVarianceManager:
    """Moves scheduled purpose variances through their life cycle and keeps a journal of what it did."""

    store: ScheduledPurposeVarianceStore
    validator: ScheduledPurposeVarianceValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledPurposeVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled purpose variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledPurposeVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled purpose variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledPurposeVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled purpose variance {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_purpose_variance_manager(
    store: ScheduledPurposeVarianceStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledPurposeVarianceManager:
    return ScheduledPurposeVarianceManager(
        store=store,
        validator=default_scheduled_purpose_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_purpose_variance_engine(flags),
    )


def scheduled_purpose_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_scheduled_purpose_variance(score: float) -> str:
    """Names the band a scheduled purpose variance score falls in."""
    if score < 7.7:
        return "elevated"
    if score < 36.5:
        return "watch"
    return "minimal"


def scheduled_purpose_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_scheduled_purpose_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
