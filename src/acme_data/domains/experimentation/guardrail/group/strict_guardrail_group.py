"""Strict guardrail groups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictGuardrailGroupStatus(StrEnum):
    """Where a strict guardrail group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictGuardrailGroup:
    """A strict guardrail group. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    drift: float
    segment: str
    category: str
    floor_value: float
    channel: str
    starts_at: int
    approved: bool
    summary: str
    status: StrictGuardrailGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGuardrailGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictGuardrailGroupStatus) -> bool:
        match self.status:
            case StrictGuardrailGroupStatus.PLANNED:
                match next_:
                    case StrictGuardrailGroupStatus.CANCELLED:
                        return True
                return False
            case StrictGuardrailGroupStatus.SCHEDULED:
                return next_ == StrictGuardrailGroupStatus.COMPLETED or next_ == StrictGuardrailGroupStatus.CANCELLED
            case StrictGuardrailGroupStatus.IN_PROGRESS:
                return next_ == StrictGuardrailGroupStatus.COMPLETED or next_ == StrictGuardrailGroupStatus.CANCELLED
            case StrictGuardrailGroupStatus.COMPLETED:
                return next_ == StrictGuardrailGroupStatus.CANCELLED
        return False

    def move_to(self, next_: StrictGuardrailGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict guardrail group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'strict guardrail group'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.starts_at) + float(self.window_days), 2)

    def copy(self) -> StrictGuardrailGroup:
        return StrictGuardrailGroup(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            drift=self.drift,
            segment=self.segment,
            category=self.category,
            floor_value=self.floor_value,
            channel=self.channel,
            starts_at=self.starts_at,
            approved=self.approved,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_guardrail_group(code: str, title: str) -> StrictGuardrailGroup:
    """Starts a strict guardrail group in status planned."""
    return StrictGuardrailGroup(
        code=code,
        title=title,
        window_days=0,
        drift=0.0,
        segment="",
        category="",
        floor_value=0.0,
        channel="",
        starts_at=0,
        approved=False,
        summary="",
        status=StrictGuardrailGroupStatus.PLANNED,
    )


class StrictGuardrailGroupRule(Protocol):
    """A rule a strict guardrail group must pass. Check returns its problems, or none."""

    def check(self, item: StrictGuardrailGroup) -> list[str]: ...


@dataclass
class StrictGuardrailGroupStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictGuardrailGroup) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictGuardrailGroupTitleLengthRule:
    max_length: int

    def check(self, item: StrictGuardrailGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGuardrailGroupFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StrictGuardrailGroup) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class StrictGuardrailGroupRequiredCategoryRule:
    message: str

    def check(self, item: StrictGuardrailGroup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGuardrailGroupValidator:
    """Runs every rule of a strict guardrail group."""

    rules: list[StrictGuardrailGroupRule]

    def validate(self, item: StrictGuardrailGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictGuardrailGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGuardrailGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_guardrail_group_validator() -> StrictGuardrailGroupValidator:
    return StrictGuardrailGroupValidator(
        rules=[StrictGuardrailGroupStartsAtRangeRule(min=86400, max=86400), StrictGuardrailGroupTitleLengthRule(max_length=120), StrictGuardrailGroupFloorValueRangeRule(min=10.0, max=1319.7), StrictGuardrailGroupRequiredCategoryRule(message="strict guardrail group needs this field")],
    )


class StrictGuardrailGroupStore(Protocol):
    """Keeps strict guardrail groups by code."""

    def find(self, code: str) -> StrictGuardrailGroup | None: ...

    def save(self, item: StrictGuardrailGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictGuardrailGroup]: ...


@dataclass
class MemoryStrictGuardrailGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictGuardrailGroup]
    order: list[str]

    def find(self, code: str) -> StrictGuardrailGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictGuardrailGroup) -> None:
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

    def list(self) -> list[StrictGuardrailGroup]:
        out: list[StrictGuardrailGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_guardrail_group_store() -> StrictGuardrailGroupStore:
    return MemoryStrictGuardrailGroupStore(items={}, order=[])


@dataclass
class CachedStrictGuardrailGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictGuardrailGroupStore
    entries: dict[str, StrictGuardrailGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictGuardrailGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictGuardrailGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictGuardrailGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictGuardrailGroup]:
        return self.inner.list()


def new_cached_strict_guardrail_group_store(
    inner: MemoryStrictGuardrailGroupStore,
    ttl: int,
    clock: Clock,
) -> StrictGuardrailGroupStore:
    return CachedStrictGuardrailGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictGuardrailGroupQuery:
    """Selects strict guardrail groups. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictGuardrailGroup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictGuardrailGroup]) -> list[StrictGuardrailGroup]:
        matched: list[StrictGuardrailGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_guardrail_groups(
    store: StrictGuardrailGroupStore,
    query: StrictGuardrailGroupQuery,
) -> list[StrictGuardrailGroup]:
    return query.apply(store.list())


class StrictGuardrailGroupModifier(Protocol):
    """One step of the strict guardrail group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictGuardrailGroup, value: float) -> float: ...


@dataclass
class SegmentStrictGuardrailGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictGuardrailGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictGuardrailGroupStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: StrictGuardrailGroup, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredStrictGuardrailGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictGuardrailGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStrictGuardrailGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictGuardrailGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictGuardrailGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictGuardrailGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictGuardrailGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictGuardrailGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictGuardrailGroupEngine:
    """Runs the strict guardrail group steps in order and keeps a trace of each."""

    steps: list[StrictGuardrailGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictGuardrailGroup) -> float:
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

    def evaluate_all(self, items: list[StrictGuardrailGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_guardrail_group_engine() -> StrictGuardrailGroupEngine:
    return StrictGuardrailGroupEngine(
        steps=[SegmentStrictGuardrailGroupAdjuster(factors={"south": 1.21, "online": 0.92}), StrictGuardrailGroupStartsAtOffsetAdjuster(weight=1.28), TieredStrictGuardrailGroupAdjuster(bounds=[1485.0, 5275.0, 7007.0, 9132.0], rates=[1.09, 0.81, 1.03, 1.03]), PercentStrictGuardrailGroupAdjuster(percent=8.1), MinimumStrictGuardrailGroupAdjuster(minimum=21.6), RoundingStrictGuardrailGroupAdjuster(step=0.05)],
        trace=[],
        floor=2.0,
        ceiling=11322.5,
    )


@dataclass
class StrictGuardrailGroupView:
    """How screens and exports show a strict guardrail group."""

    code: str
    title: str
    window_days: str
    drift_text: str
    segment: str
    category: str
    floor_value: str
    channel: str
    starts_at: str
    approved: str
    summary: str
    status_label: str


def to_strict_guardrail_group_view(item: StrictGuardrailGroup) -> StrictGuardrailGroupView:
    return StrictGuardrailGroupView(
        code=item.code,
        title=truncate(item.title, 64),
        window_days=str(item.window_days),
        drift_text=format(item.drift, ".2f"),
        segment=item.segment,
        category=item.category,
        floor_value=format(item.floor_value, ".2f"),
        channel=item.channel,
        starts_at=str(item.starts_at),
        approved=f"{item.approved}",
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_strict_guardrail_group_views(items: list[StrictGuardrailGroup]) -> list[StrictGuardrailGroupView]:
    views: list[StrictGuardrailGroupView] = []
    for item in items:
        views.append(to_strict_guardrail_group_view(item))
    return views


def sum_strict_guardrail_group_view(view: StrictGuardrailGroupView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_window_days) + parsed_drift + parsed_floor_value


@dataclass
class StrictGuardrailGroupManager:
    """Moves strict guardrail groups through their life cycle and keeps a journal of what it did."""

    store: StrictGuardrailGroupStore
    validator: StrictGuardrailGroupValidator
    clock: Clock
    journal: list[str]
    engine: StrictGuardrailGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict guardrail group {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictGuardrailGroupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict guardrail group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictGuardrailGroupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict guardrail group {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_guardrail_group_manager(
    store: StrictGuardrailGroupStore,
    clock: Clock,
) -> StrictGuardrailGroupManager:
    return StrictGuardrailGroupManager(
        store=store,
        validator=default_strict_guardrail_group_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_guardrail_group_engine(),
    )


def classify_strict_guardrail_group(score: float) -> str:
    """Names the band a strict guardrail group score falls in."""
    if score < 15.7:
        return "elevated"
    if score < 47.7:
        return "low"
    if score < 77.5:
        return "medium"
    return "watch"


def strict_guardrail_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_strict_guardrail_group_code(code: str) -> str:
    """Puts a strict guardrail group code in its canonical SGG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SGG-"):
        return clean
    return f"SGG-{clean.replace(' ', '-')}"


def probe_strict_guardrail_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-guardrail-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
