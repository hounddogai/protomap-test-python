"""Default dead letter schedules: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.assignment.fallback_dead_letter_tier import (
    FallbackDeadLetterTier,
    fallback_dead_letter_tier_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class DefaultDeadLetterScheduleStatus(StrEnum):
    """Where a default dead letter schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultDeadLetterSchedule:
    """A default dead letter schedule. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    revision: int
    weight: float
    approved: bool
    contact_email: str
    currency: str
    source: str
    watermark: int
    status: DefaultDeadLetterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeadLetterScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeadLetterScheduleStatus) -> bool:
        match self.status:
            case DefaultDeadLetterScheduleStatus.OPEN:
                return next_ == DefaultDeadLetterScheduleStatus.RESOLVED
            case DefaultDeadLetterScheduleStatus.IN_REVIEW:
                match next_:
                    case DefaultDeadLetterScheduleStatus.RESOLVED:
                        return True
                return False
            case DefaultDeadLetterScheduleStatus.RESOLVED:
                return next_ == DefaultDeadLetterScheduleStatus.ARCHIVED
            case DefaultDeadLetterScheduleStatus.REOPENED:
                return next_ == DefaultDeadLetterScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultDeadLetterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dead letter schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.watermark) * self.weight, 2)

    def copy(self) -> DefaultDeadLetterSchedule:
        return DefaultDeadLetterSchedule(
            code=self.code,
            name=self.name,
            partition=self.partition,
            revision=self.revision,
            weight=self.weight,
            approved=self.approved,
            contact_email=self.contact_email,
            currency=self.currency,
            source=self.source,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_dead_letter_schedule(code: str, name: str) -> DefaultDeadLetterSchedule:
    """Starts a default dead letter schedule in status open."""
    return DefaultDeadLetterSchedule(
        code=code,
        name=name,
        partition="",
        revision=0,
        weight=0.0,
        approved=False,
        contact_email="",
        currency="",
        source="",
        watermark=0,
        status=DefaultDeadLetterScheduleStatus.OPEN,
    )


class DefaultDeadLetterScheduleRule(Protocol):
    """A rule a default dead letter schedule must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeadLetterSchedule) -> list[str]: ...


@dataclass
class DefaultDeadLetterScheduleRequiredCodeRule:
    message: str

    def check(self, item: DefaultDeadLetterSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeadLetterScheduleCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterScheduleAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: DefaultDeadLetterSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is stale"]
        return []


@dataclass
class DefaultDeadLetterScheduleRequiredContactEmailRule:
    message: str

    def check(self, item: DefaultDeadLetterSchedule) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeadLetterScheduleValidator:
    """Runs every rule of a default dead letter schedule."""

    rules: list[DefaultDeadLetterScheduleRule]

    def validate(self, item: DefaultDeadLetterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDeadLetterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeadLetterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dead_letter_schedule_validator() -> DefaultDeadLetterScheduleValidator:
    return DefaultDeadLetterScheduleValidator(
        rules=[DefaultDeadLetterScheduleRequiredCodeRule(message="default dead letter schedule needs this field"), DefaultDeadLetterScheduleCodeLengthRule(max_length=1000), DefaultDeadLetterScheduleAllowedCurrencyRule(allowed=["batched"]), DefaultDeadLetterScheduleRequiredContactEmailRule(message="default dead letter schedule needs this field")],
    )


class DefaultDeadLetterScheduleStore(Protocol):
    """Keeps default dead letter schedules by code."""

    def find(self, code: str) -> DefaultDeadLetterSchedule | None: ...

    def save(self, item: DefaultDeadLetterSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDeadLetterSchedule]: ...


@dataclass
class MemoryDefaultDeadLetterScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDeadLetterSchedule]
    order: list[str]

    def find(self, code: str) -> DefaultDeadLetterSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDeadLetterSchedule) -> None:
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

    def list(self) -> list[DefaultDeadLetterSchedule]:
        out: list[DefaultDeadLetterSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dead_letter_schedule_store() -> DefaultDeadLetterScheduleStore:
    return MemoryDefaultDeadLetterScheduleStore(items={}, order=[])


@dataclass
class CachedDefaultDeadLetterScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDeadLetterScheduleStore
    entries: dict[str, DefaultDeadLetterSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDeadLetterSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDeadLetterSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDeadLetterSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDeadLetterSchedule]:
        return self.inner.list()


def new_cached_default_dead_letter_schedule_store(
    inner: MemoryDefaultDeadLetterScheduleStore,
    ttl: int,
    clock: Clock,
) -> DefaultDeadLetterScheduleStore:
    return CachedDefaultDeadLetterScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDeadLetterScheduleQuery:
    """Selects default dead letter schedules. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDeadLetterSchedule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDeadLetterSchedule]) -> list[DefaultDeadLetterSchedule]:
        matched: list[DefaultDeadLetterSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dead_letter_schedules(
    store: DefaultDeadLetterScheduleStore,
    query: DefaultDeadLetterScheduleQuery,
) -> list[DefaultDeadLetterSchedule]:
    return query.apply(store.list())


class DefaultDeadLetterScheduleModifier(Protocol):
    """One step of the default dead letter schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDeadLetterSchedule, value: float) -> float: ...


@dataclass
class TieredDefaultDeadLetterScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultDeadLetterSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultDeadLetterScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDeadLetterSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceDefaultDeadLetterScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DefaultDeadLetterSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultDeadLetterScheduleEngine:
    """Runs the default dead letter schedule steps in order and keeps a trace of each."""

    steps: list[DefaultDeadLetterScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultDeadLetterSchedule) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultDeadLetterSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_dead_letter_schedule_engine() -> DefaultDeadLetterScheduleEngine:
    return DefaultDeadLetterScheduleEngine(
        steps=[TieredDefaultDeadLetterScheduleAdjuster(bounds=[68.0, 1969.0], rates=[0.87, 0.98]), PercentDefaultDeadLetterScheduleAdjuster(percent=-0.7), SourceDefaultDeadLetterScheduleAdjuster(factors={"south": 1.01, "online": 0.93})],
        trace=[],
        floor=4.8,
        ceiling=48460.7,
    )


@dataclass
class DefaultDeadLetterScheduleView:
    """How screens and exports show a default dead letter schedule."""

    code: str
    name: str
    partition: str
    revision_text: str
    weight: str
    approved: str
    contact_email: str
    currency_text: str
    source_text: str
    watermark_text: str
    status_label: str


def to_default_dead_letter_schedule_view(item: DefaultDeadLetterSchedule) -> DefaultDeadLetterScheduleView:
    return DefaultDeadLetterScheduleView(
        code=item.code,
        name=item.name,
        partition=item.partition,
        revision_text=str(item.revision),
        weight=format(item.weight, ".2f"),
        approved=f"{item.approved}",
        contact_email=item.contact_email,
        currency_text=truncate(item.currency, 120),
        source_text=item.source,
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_default_dead_letter_schedule_views(
    items: list[DefaultDeadLetterSchedule],
) -> list[DefaultDeadLetterScheduleView]:
    views: list[DefaultDeadLetterScheduleView] = []
    for item in items:
        views.append(to_default_dead_letter_schedule_view(item))
    return views


def sum_default_dead_letter_schedule_view(view: DefaultDeadLetterScheduleView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_weight = float(view.weight)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_revision) + parsed_weight + float(parsed_watermark)


@dataclass
class DefaultDeadLetterScheduleManager:
    """Moves default dead letter schedules through their life cycle and keeps a journal of what it did."""

    store: DefaultDeadLetterScheduleStore
    validator: DefaultDeadLetterScheduleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultDeadLetterScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dead letter schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDeadLetterScheduleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dead letter schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDeadLetterScheduleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dead letter schedule {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_default_dead_letter_schedule_manager(
    store: DefaultDeadLetterScheduleStore,
    clock: Clock,
) -> DefaultDeadLetterScheduleManager:
    return DefaultDeadLetterScheduleManager(
        store=store,
        validator=default_default_dead_letter_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_default_dead_letter_schedule_engine(),
    )


def default_dead_letter_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_dead_letter_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_fallback_dead_letter_tiers_for_schedule(items: list[FallbackDeadLetterTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_default_dead_letter_schedules_from_tier(
    items: list[FallbackDeadLetterTier],
) -> list[DefaultDeadLetterSchedule]:
    out: list[DefaultDeadLetterSchedule] = []
    for item in items:
        derived = new_default_dead_letter_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_default_dead_letter_schedule(item: DefaultDeadLetterSchedule) -> float:
    return fallback_dead_letter_tier_weight(6, True)
