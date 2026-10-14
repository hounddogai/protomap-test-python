"""Throttle overrides: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.score.backfill_reservation import (
    BackfillReservation,
    backfill_reservation_weight,
)
from acme_data.domains.ingestion.cursor.allocation.default_cursor_template import DefaultCursorTemplate
from acme_data.domains.ingestion.cursor.allocation.global_cursor_forecast import (
    normalize_global_cursor_forecast_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ThrottleOverrideStatus(StrEnum):
    """Where a throttle override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ThrottleOverride:
    """A throttle override as the throttle team keeps it."""

    code: str
    title: str
    archived: bool
    label: str
    expires_at: int
    description: str
    status: ThrottleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ThrottleOverrideStatus) -> bool:
        match self.status:
            case ThrottleOverrideStatus.PROPOSED:
                return next_ == ThrottleOverrideStatus.WITHDRAWN
            case ThrottleOverrideStatus.APPROVED:
                match next_:
                    case ThrottleOverrideStatus.REJECTED:
                        return True
                return False
            case ThrottleOverrideStatus.REJECTED:
                return next_ == ThrottleOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: ThrottleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> ThrottleOverride:
        return ThrottleOverride(
            code=self.code,
            title=self.title,
            archived=self.archived,
            label=self.label,
            expires_at=self.expires_at,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_throttle_override(code: str, title: str) -> ThrottleOverride:
    """Starts a throttle override in status proposed."""
    return ThrottleOverride(
        code=code,
        title=title,
        archived=False,
        label="",
        expires_at=0,
        description="",
        status=ThrottleOverrideStatus.PROPOSED,
    )


class ThrottleOverrideRule(Protocol):
    """A rule a throttle override must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleOverride) -> list[str]: ...


@dataclass
class ThrottleOverrideDescriptionLengthRule:
    max_length: int

    def check(self, item: ThrottleOverride) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleOverrideRequiredDescriptionRule:
    message: str

    def check(self, item: ThrottleOverride) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleOverrideValidator:
    """Runs every rule of a throttle override."""

    rules: list[ThrottleOverrideRule]

    def validate(self, item: ThrottleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_override_validator() -> ThrottleOverrideValidator:
    return ThrottleOverrideValidator(
        rules=[ThrottleOverrideDescriptionLengthRule(max_length=80), ThrottleOverrideCodeLengthRule(max_length=86400), ThrottleOverrideRequiredDescriptionRule(message="throttle override needs a value")],
    )


class ThrottleOverrideStore(Protocol):
    """Keeps throttle overrides by code."""

    def find(self, code: str) -> ThrottleOverride | None: ...

    def save(self, item: ThrottleOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleOverride]: ...


@dataclass
class MemoryThrottleOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleOverride]
    order: list[str]

    def find(self, code: str) -> ThrottleOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleOverride) -> None:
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

    def list(self) -> list[ThrottleOverride]:
        out: list[ThrottleOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_override_store() -> ThrottleOverrideStore:
    return MemoryThrottleOverrideStore(items={}, order=[])


@dataclass
class CachedThrottleOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleOverrideStore
    entries: dict[str, ThrottleOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleOverride]:
        return self.inner.list()


def new_cached_throttle_override_store(
    inner: MemoryThrottleOverrideStore,
    ttl: int,
    clock: Clock,
) -> ThrottleOverrideStore:
    return CachedThrottleOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleOverrideQuery:
    """Selects throttle overrides. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleOverride]) -> list[ThrottleOverride]:
        matched: list[ThrottleOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_overrides(store: ThrottleOverrideStore, query: ThrottleOverrideQuery) -> list[ThrottleOverride]:
    return query.apply(store.list())


class ThrottleOverrideStep(Protocol):
    """One step of the throttle override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleOverride, value: float) -> float: ...


@dataclass
class PercentThrottleOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleThrottleOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ThrottleOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleOverrideExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ThrottleOverride, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumThrottleOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredThrottleOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingThrottleOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ThrottleOverrideEngine:
    """Runs the throttle override steps in order and keeps a trace of each."""

    steps: list[ThrottleOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ThrottleOverride) -> float:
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

    def evaluate_all(self, items: list[ThrottleOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_throttle_override_engine() -> ThrottleOverrideEngine:
    return ThrottleOverrideEngine(
        steps=[PercentThrottleOverrideAdjuster(percent=-13.3), TitleThrottleOverrideAdjuster(factors={"north": 1.14, "west": 1.29, "retail": 0.91}), ThrottleOverrideExpiresAtOffsetAdjuster(weight=0.75), MinimumThrottleOverrideAdjuster(minimum=45.6), TieredThrottleOverrideAdjuster(bounds=[1866.0, 2714.0, 8006.0, 9945.0], rates=[1.13, 1.14, 0.86, 1.18]), RoundingThrottleOverrideAdjuster(step=1.0)],
        trace=[],
        floor=3.0,
        ceiling=53522.1,
    )


@dataclass
class ThrottleOverrideView:
    """How screens and exports show a throttle override."""

    code: str
    title: str
    archived: str
    label_text: str
    expires_at: str
    description_text: str
    status_label: str


def to_throttle_override_view(item: ThrottleOverride) -> ThrottleOverrideView:
    return ThrottleOverrideView(
        code=truncate(item.code, 64),
        title=item.title,
        archived=f"{item.archived}",
        label_text=truncate(item.label, 120),
        expires_at=str(item.expires_at),
        description_text=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_throttle_override_views(items: list[ThrottleOverride]) -> list[ThrottleOverrideView]:
    views: list[ThrottleOverrideView] = []
    for item in items:
        views.append(to_throttle_override_view(item))
    return views


def sum_throttle_override_view(view: ThrottleOverrideView) -> float:
    parsed_expires_at = int(view.expires_at)
    return float(parsed_expires_at)


def probe_throttle_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_throttle_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_backfill_reservations_for_override(items: list[BackfillReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_throttle_overrides_from_reservation(items: list[BackfillReservation]) -> list[ThrottleOverride]:
    out: list[ThrottleOverride] = []
    for item in items:
        derived = new_throttle_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_throttle_override(item: ThrottleOverride) -> float:
    return backfill_reservation_weight(4, True)


def summarize_default_cursor_templates_for_override(items: list[DefaultCursorTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_throttle_overrides_from_template(items: list[DefaultCursorTemplate]) -> list[ThrottleOverride]:
    out: list[ThrottleOverride] = []
    for item in items:
        derived = new_throttle_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_throttle_override(item: ThrottleOverride) -> str:
    return normalize_global_cursor_forecast_code(item.code)
