"""Adaptive cell run overrides: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.milestone.fallback_parameter_summary import (
    FallbackParameterSummary,
    fallback_parameter_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveCellRunOverrideStatus(StrEnum):
    """Where a adaptive cell run override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveCellRunOverride:
    """A adaptive cell run override. Its code is unique within a tenant."""

    code: str
    name: str
    freshness_hours: int
    channel: str
    archived: bool
    segment: str
    timezone: str
    null_ratio: float
    maximum: float
    expires_at: int
    status: AdaptiveCellRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCellRunOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCellRunOverrideStatus) -> bool:
        match self.status:
            case AdaptiveCellRunOverrideStatus.OPEN:
                return next_ == AdaptiveCellRunOverrideStatus.REOPENED
            case AdaptiveCellRunOverrideStatus.IN_REVIEW:
                return next_ == AdaptiveCellRunOverrideStatus.ARCHIVED
            case AdaptiveCellRunOverrideStatus.RESOLVED:
                return next_ == AdaptiveCellRunOverrideStatus.ARCHIVED
            case AdaptiveCellRunOverrideStatus.REOPENED:
                return next_ == AdaptiveCellRunOverrideStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveCellRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cell run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_volume(self) -> float:
        return round(float(self.expires_at) - self.null_ratio, 2)

    def copy(self) -> AdaptiveCellRunOverride:
        return AdaptiveCellRunOverride(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            channel=self.channel,
            archived=self.archived,
            segment=self.segment,
            timezone=self.timezone,
            null_ratio=self.null_ratio,
            maximum=self.maximum,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_cell_run_override(code: str, name: str) -> AdaptiveCellRunOverride:
    """Starts a adaptive cell run override in status open."""
    return AdaptiveCellRunOverride(
        code=code,
        name=name,
        freshness_hours=0,
        channel="",
        archived=False,
        segment="",
        timezone="",
        null_ratio=0.0,
        maximum=0.0,
        expires_at=0,
        status=AdaptiveCellRunOverrideStatus.OPEN,
    )


class AdaptiveCellRunOverrideRule(Protocol):
    """A rule a adaptive cell run override must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCellRunOverride) -> list[str]: ...


@dataclass
class AdaptiveCellRunOverrideFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCellRunOverride) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveCellRunOverrideMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCellRunOverride) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCellRunOverrideNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCellRunOverride) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCellRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCellRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCellRunOverrideRequiredChannelRule:
    message: str

    def check(self, item: AdaptiveCellRunOverride) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCellRunOverrideValidator:
    """Runs every rule of a adaptive cell run override."""

    rules: list[AdaptiveCellRunOverrideRule]

    def validate(self, item: AdaptiveCellRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCellRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCellRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cell_run_override_validator() -> AdaptiveCellRunOverrideValidator:
    return AdaptiveCellRunOverrideValidator(
        rules=[AdaptiveCellRunOverrideFreshnessHoursRangeRule(min=120, max=86400), AdaptiveCellRunOverrideMaximumRangeRule(min=2.6, max=199.1), AdaptiveCellRunOverrideNullRatioRangeRule(min=6.8, max=159.5), AdaptiveCellRunOverrideRequiredCodeRule(message="adaptive cell run override needs an entry"), AdaptiveCellRunOverrideRequiredChannelRule(message="adaptive cell run override needs a value")],
    )


class AdaptiveCellRunOverrideStore(Protocol):
    """Keeps adaptive cell run overrides by code."""

    def find(self, code: str) -> AdaptiveCellRunOverride | None: ...

    def save(self, item: AdaptiveCellRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCellRunOverride]: ...


@dataclass
class MemoryAdaptiveCellRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCellRunOverride]
    order: list[str]

    def find(self, code: str) -> AdaptiveCellRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCellRunOverride) -> None:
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

    def list(self) -> list[AdaptiveCellRunOverride]:
        out: list[AdaptiveCellRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_cell_run_override_store() -> AdaptiveCellRunOverrideStore:
    return MemoryAdaptiveCellRunOverrideStore(items={}, order=[])


@dataclass
class CachedAdaptiveCellRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCellRunOverrideStore
    entries: dict[str, AdaptiveCellRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCellRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCellRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCellRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCellRunOverride]:
        return self.inner.list()


def new_cached_adaptive_cell_run_override_store(
    inner: MemoryAdaptiveCellRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCellRunOverrideStore:
    return CachedAdaptiveCellRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCellRunOverrideQuery:
    """Selects adaptive cell run overrides. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCellRunOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCellRunOverride]) -> list[AdaptiveCellRunOverride]:
        matched: list[AdaptiveCellRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_cell_run_overrides(
    store: AdaptiveCellRunOverrideStore,
    query: AdaptiveCellRunOverrideQuery,
) -> list[AdaptiveCellRunOverride]:
    return query.apply(store.list())


class AdaptiveCellRunOverrideFactor(Protocol):
    """One step of the adaptive cell run override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCellRunOverride, value: float) -> float: ...


@dataclass
class MinimumAdaptiveCellRunOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCellRunOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveCellRunOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveCellRunOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelAdaptiveCellRunOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AdaptiveCellRunOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveCellRunOverrideExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: AdaptiveCellRunOverride, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class AdaptiveCellRunOverrideEngine:
    """Runs the adaptive cell run override steps in order and keeps a trace of each."""

    steps: list[AdaptiveCellRunOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveCellRunOverride) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCellRunOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_cell_run_override_engine() -> AdaptiveCellRunOverrideEngine:
    return AdaptiveCellRunOverrideEngine(
        steps=[MinimumAdaptiveCellRunOverrideAdjuster(minimum=12.2), RoundingAdaptiveCellRunOverrideAdjuster(step=0.5), ChannelAdaptiveCellRunOverrideAdjuster(factors={"central": 1.15, "north": 0.88, "west": 1.06}), AdaptiveCellRunOverrideExpiresAtOffsetAdjuster(weight=0.77)],
        trace=[],
        floor=4.4,
        ceiling=47904.0,
    )


@dataclass
class AdaptiveCellRunOverrideReport:
    """Totals of adaptive cell run overrides by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_adaptive_cell_run_override_report(
    title: str,
    items: list[AdaptiveCellRunOverride],
    clock: Clock,
) -> AdaptiveCellRunOverrideReport:
    groups: dict[str, list[AdaptiveCellRunOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveCellRunOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return AdaptiveCellRunOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveCellRunOverrideManager:
    """Moves adaptive cell run overrides through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCellRunOverrideStore
    validator: AdaptiveCellRunOverrideValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveCellRunOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cell run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCellRunOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cell run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCellRunOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cell run override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_cell_run_override_manager(
    store: AdaptiveCellRunOverrideStore,
    clock: Clock,
) -> AdaptiveCellRunOverrideManager:
    return AdaptiveCellRunOverrideManager(
        store=store,
        validator=default_adaptive_cell_run_override_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_cell_run_override_engine(),
    )


def adaptive_cell_run_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_adaptive_cell_run_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_cell_run_override_code(code: str) -> str:
    """Puts a adaptive cell run override code in its canonical ACRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACRO-"):
        return clean
    return f"ACRO-{clean.replace(' ', '-')}"


def adaptive_cell_run_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63688.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63688.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_parameter_summaries_for_override(items: list[FallbackParameterSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_adaptive_cell_run_overrides_from_summary(
    items: list[FallbackParameterSummary],
) -> list[AdaptiveCellRunOverride]:
    out: list[AdaptiveCellRunOverride] = []
    for item in items:
        derived = new_adaptive_cell_run_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_adaptive_cell_run_override(item: AdaptiveCellRunOverride) -> str:
    return fallback_parameter_summary_bucket(item.adjusted_volume())
