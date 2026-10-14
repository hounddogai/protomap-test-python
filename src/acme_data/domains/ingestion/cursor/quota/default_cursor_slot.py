"""Default cursor slots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultCursorSlotStatus(StrEnum):
    """Where a default cursor slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultCursorSlot:
    """A default cursor slot. Its code is unique within a tenant."""

    code: str
    label: str
    locale: str
    threshold: float
    country: str
    created_at: int
    ratio: float
    duration_minutes: int
    owner_team: str
    notes: str
    minimum: float
    status: DefaultCursorSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCursorSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultCursorSlotStatus) -> bool:
        match self.status:
            case DefaultCursorSlotStatus.CREATED:
                match next_:
                    case DefaultCursorSlotStatus.PUBLISHED | DefaultCursorSlotStatus.RETIRED:
                        return True
                return False
            case DefaultCursorSlotStatus.VALIDATED:
                return next_ == DefaultCursorSlotStatus.RETIRED
            case DefaultCursorSlotStatus.PUBLISHED:
                match next_:
                    case DefaultCursorSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCursorSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cursor slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(self.threshold - self.ratio, 2)

    def copy(self) -> DefaultCursorSlot:
        return DefaultCursorSlot(
            code=self.code,
            label=self.label,
            locale=self.locale,
            threshold=self.threshold,
            country=self.country,
            created_at=self.created_at,
            ratio=self.ratio,
            duration_minutes=self.duration_minutes,
            owner_team=self.owner_team,
            notes=self.notes,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_cursor_slot(code: str, label: str) -> DefaultCursorSlot:
    """Starts a default cursor slot in status created."""
    return DefaultCursorSlot(
        code=code,
        label=label,
        locale="",
        threshold=0.0,
        country="",
        created_at=0,
        ratio=0.0,
        duration_minutes=0,
        owner_team="",
        notes="",
        minimum=0.0,
        status=DefaultCursorSlotStatus.CREATED,
    )


class DefaultCursorSlotRule(Protocol):
    """A rule a default cursor slot must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCursorSlot) -> list[str]: ...


@dataclass
class DefaultCursorSlotRequiredLocaleRule:
    message: str

    def check(self, item: DefaultCursorSlot) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorSlotLabelLengthRule:
    max_length: int

    def check(self, item: DefaultCursorSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCursorSlotCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCursorSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCursorSlotLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultCursorSlot) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCursorSlotRequiredCountryRule:
    message: str

    def check(self, item: DefaultCursorSlot) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorSlotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCursorSlot) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class DefaultCursorSlotValidator:
    """Runs every rule of a default cursor slot."""

    rules: list[DefaultCursorSlotRule]

    def validate(self, item: DefaultCursorSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCursorSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCursorSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cursor_slot_validator() -> DefaultCursorSlotValidator:
    return DefaultCursorSlotValidator(
        rules=[DefaultCursorSlotRequiredLocaleRule(message="default cursor slot needs this field"), DefaultCursorSlotLabelLengthRule(max_length=16), DefaultCursorSlotCodeLengthRule(max_length=1000), DefaultCursorSlotLocaleLengthRule(max_length=120), DefaultCursorSlotRequiredCountryRule(message="default cursor slot needs an entry"), DefaultCursorSlotDurationMinutesRangeRule(min=255, max=1000)],
    )


class DefaultCursorSlotStore(Protocol):
    """Keeps default cursor slots by code."""

    def find(self, code: str) -> DefaultCursorSlot | None: ...

    def save(self, item: DefaultCursorSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCursorSlot]: ...


@dataclass
class MemoryDefaultCursorSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCursorSlot]
    order: list[str]

    def find(self, code: str) -> DefaultCursorSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCursorSlot) -> None:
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

    def list(self) -> list[DefaultCursorSlot]:
        out: list[DefaultCursorSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cursor_slot_store() -> DefaultCursorSlotStore:
    return MemoryDefaultCursorSlotStore(items={}, order=[])


@dataclass
class CachedDefaultCursorSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCursorSlotStore
    entries: dict[str, DefaultCursorSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCursorSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCursorSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCursorSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCursorSlot]:
        return self.inner.list()


def new_cached_default_cursor_slot_store(
    inner: MemoryDefaultCursorSlotStore,
    ttl: int,
    clock: Clock,
) -> DefaultCursorSlotStore:
    return CachedDefaultCursorSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultCursorSlotQuery:
    """Selects default cursor slots. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCursorSlot) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCursorSlot]) -> list[DefaultCursorSlot]:
        matched: list[DefaultCursorSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cursor_slots(
    store: DefaultCursorSlotStore,
    query: DefaultCursorSlotQuery,
) -> list[DefaultCursorSlot]:
    return query.apply(store.list())


class DefaultCursorSlotStep(Protocol):
    """One step of the default cursor slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCursorSlot, value: float) -> float: ...


@dataclass
class RoundingDefaultCursorSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCursorSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultCursorSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCursorSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultCursorSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCursorSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultCursorSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCursorSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultCursorSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCursorSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleDefaultCursorSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DefaultCursorSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultCursorSlotEngine:
    """Runs the default cursor slot steps in order and keeps a trace of each."""

    steps: list[DefaultCursorSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultCursorSlot) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCursorSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_cursor_slot_engine(flags: Registry) -> DefaultCursorSlotEngine:
    return DefaultCursorSlotEngine(
        steps=[RoundingDefaultCursorSlotAdjuster(step=1.0), MinimumDefaultCursorSlotAdjuster(minimum=44.8), CapDefaultCursorSlotAdjuster(cap=33027.0), FlaggedDefaultCursorSlotAdjuster(flags=flags, flag="default-cursor-slot-lenient", percent=-0.3), PercentDefaultCursorSlotAdjuster(percent=0.5), LocaleDefaultCursorSlotAdjuster(factors={"central": 0.81, "east": 1.29, "west": 1.17})],
        trace=[],
        floor=4.3,
        ceiling=1381.8,
    )


def merge_default_cursor_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_cursor_slot(score: float) -> str:
    """Names the band a default cursor slot score falls in."""
    if score < 65.6:
        return "watch"
    if score < 97.4:
        return "elevated"
    return "low"


def probe_default_cursor_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cursor-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def default_cursor_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
