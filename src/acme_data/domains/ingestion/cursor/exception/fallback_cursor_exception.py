"""Fallback cursor exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FallbackCursorExceptionStatus(StrEnum):
    """Where a fallback cursor exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackCursorException:
    """A fallback cursor exception as the cursor team keeps it."""

    code: str
    label: str
    segment: str
    source: str
    column: str
    margin: float
    country: str
    row_count: int
    duration_minutes: int
    quantity: int
    threshold: float
    status: FallbackCursorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCursorExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackCursorExceptionStatus) -> bool:
        match self.status:
            case FallbackCursorExceptionStatus.PROPOSED:
                return next_ == FallbackCursorExceptionStatus.APPROVED or next_ == FallbackCursorExceptionStatus.REJECTED
            case FallbackCursorExceptionStatus.APPROVED:
                match next_:
                    case FallbackCursorExceptionStatus.REJECTED | FallbackCursorExceptionStatus.WITHDRAWN:
                        return True
                return False
            case FallbackCursorExceptionStatus.REJECTED:
                match next_:
                    case FallbackCursorExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCursorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cursor exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback cursor exception'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.quantity) - float(self.row_count), 2)

    def copy(self) -> FallbackCursorException:
        return FallbackCursorException(
            code=self.code,
            label=self.label,
            segment=self.segment,
            source=self.source,
            column=self.column,
            margin=self.margin,
            country=self.country,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            quantity=self.quantity,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_cursor_exception(code: str, label: str) -> FallbackCursorException:
    """Starts a fallback cursor exception in status proposed."""
    return FallbackCursorException(
        code=code,
        label=label,
        segment="",
        source="",
        column="",
        margin=0.0,
        country="",
        row_count=0,
        duration_minutes=0,
        quantity=0,
        threshold=0.0,
        status=FallbackCursorExceptionStatus.PROPOSED,
    )


class FallbackCursorExceptionRule(Protocol):
    """A rule a fallback cursor exception must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCursorException) -> list[str]: ...


@dataclass
class FallbackCursorExceptionRequiredCodeRule:
    message: str

    def check(self, item: FallbackCursorException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCursorExceptionCodeLengthRule:
    max_length: int

    def check(self, item: FallbackCursorException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCursorExceptionAllowedColumnRule:
    allowed: list[str]

    def check(self, item: FallbackCursorException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is below minimum"]
        return []


@dataclass
class FallbackCursorExceptionRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCursorException) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCursorExceptionRequiredSegmentRule:
    message: str

    def check(self, item: FallbackCursorException) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCursorExceptionSegmentLengthRule:
    max_length: int

    def check(self, item: FallbackCursorException) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCursorExceptionValidator:
    """Runs every rule of a fallback cursor exception."""

    rules: list[FallbackCursorExceptionRule]

    def validate(self, item: FallbackCursorException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackCursorException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCursorException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cursor_exception_validator() -> FallbackCursorExceptionValidator:
    return FallbackCursorExceptionValidator(
        rules=[FallbackCursorExceptionRequiredCodeRule(message="fallback cursor exception needs this field"), FallbackCursorExceptionCodeLengthRule(max_length=64), FallbackCursorExceptionAllowedColumnRule(allowed=["rolling", "strict"]), FallbackCursorExceptionRowCountRangeRule(min=1000, max=86400), FallbackCursorExceptionRequiredSegmentRule(message="fallback cursor exception needs a value"), FallbackCursorExceptionSegmentLengthRule(max_length=86400)],
    )


class FallbackCursorExceptionStore(Protocol):
    """Keeps fallback cursor exceptions by code."""

    def find(self, code: str) -> FallbackCursorException | None: ...

    def save(self, item: FallbackCursorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCursorException]: ...


@dataclass
class MemoryFallbackCursorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCursorException]
    order: list[str]

    def find(self, code: str) -> FallbackCursorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCursorException) -> None:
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

    def list(self) -> list[FallbackCursorException]:
        out: list[FallbackCursorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cursor_exception_store() -> FallbackCursorExceptionStore:
    return MemoryFallbackCursorExceptionStore(items={}, order=[])


@dataclass
class CachedFallbackCursorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCursorExceptionStore
    entries: dict[str, FallbackCursorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCursorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCursorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCursorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCursorException]:
        return self.inner.list()


def new_cached_fallback_cursor_exception_store(
    inner: MemoryFallbackCursorExceptionStore,
    ttl: int,
    clock: Clock,
) -> FallbackCursorExceptionStore:
    return CachedFallbackCursorExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCursorExceptionQuery:
    """Selects fallback cursor exceptions. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCursorException) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCursorException]) -> list[FallbackCursorException]:
        matched: list[FallbackCursorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cursor_exceptions(
    store: FallbackCursorExceptionStore,
    query: FallbackCursorExceptionQuery,
) -> list[FallbackCursorException]:
    return query.apply(store.list())


class FallbackCursorExceptionModifier(Protocol):
    """One step of the fallback cursor exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCursorException, value: float) -> float: ...


@dataclass
class SegmentFallbackCursorExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FallbackCursorException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackCursorExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackCursorException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackCursorExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCursorException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackCursorExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackCursorException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackCursorExceptionMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: FallbackCursorException, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class PercentFallbackCursorExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackCursorException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackCursorExceptionEngine:
    """Runs the fallback cursor exception steps in order and keeps a trace of each."""

    steps: list[FallbackCursorExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackCursorException) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackCursorException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_cursor_exception_engine(flags: Registry) -> FallbackCursorExceptionEngine:
    return FallbackCursorExceptionEngine(
        steps=[SegmentFallbackCursorExceptionAdjuster(factors={"retail": 0.86, "east": 1.08, "north": 1.02}), RoundingFallbackCursorExceptionAdjuster(step=0.5), FlaggedFallbackCursorExceptionAdjuster(flags=flags, flag="fallback-cursor-exception-global", percent=0.6), TieredFallbackCursorExceptionAdjuster(bounds=[3413.0, 6912.0, 8995.0], rates=[0.84, 0.9, 0.95]), FallbackCursorExceptionMarginOffsetAdjuster(weight=1.83), PercentFallbackCursorExceptionAdjuster(percent=-15.3)],
        trace=[],
        floor=5.0,
        ceiling=76265.3,
    )


@dataclass
class FallbackCursorExceptionView:
    """How screens and exports show a fallback cursor exception."""

    code: str
    label_text: str
    segment: str
    source: str
    column_text: str
    margin_text: str
    country_text: str
    row_count: str
    duration_minutes: str
    quantity_text: str
    threshold_text: str
    status_label: str


def to_fallback_cursor_exception_view(item: FallbackCursorException) -> FallbackCursorExceptionView:
    return FallbackCursorExceptionView(
        code=truncate(item.code, 40),
        label_text=item.label,
        segment=truncate(item.segment, 64),
        source=item.source,
        column_text=truncate(item.column, 80),
        margin_text=format(item.margin, ".2f"),
        country_text=truncate(item.country, 64),
        row_count=str(item.row_count),
        duration_minutes=str(item.duration_minutes),
        quantity_text=str(item.quantity),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_cursor_exception_views(items: list[FallbackCursorException]) -> list[FallbackCursorExceptionView]:
    views: list[FallbackCursorExceptionView] = []
    for item in items:
        views.append(to_fallback_cursor_exception_view(item))
    return views


def sum_fallback_cursor_exception_view(view: FallbackCursorExceptionView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_row_count = int(view.row_count)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_margin + float(parsed_row_count) + float(parsed_duration_minutes)


@dataclass
class FallbackCursorExceptionCoordinator:
    """Moves fallback cursor exceptions through their life cycle and keeps a journal of what it did."""

    store: FallbackCursorExceptionStore
    validator: FallbackCursorExceptionValidator
    clock: Clock
    journal: list[str]
    engine: FallbackCursorExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cursor exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCursorExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cursor exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCursorExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cursor exception {code} not found")
        result = self.engine.compute(item)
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


def new_fallback_cursor_exception_coordinator(
    store: FallbackCursorExceptionStore,
    clock: Clock,
    flags: Registry,
) -> FallbackCursorExceptionCoordinator:
    return FallbackCursorExceptionCoordinator(
        store=store,
        validator=default_fallback_cursor_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_cursor_exception_engine(flags),
    )


def fallback_cursor_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def fallback_cursor_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
