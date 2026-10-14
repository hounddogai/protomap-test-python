"""Seasonal metric tiers: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.cycle.adaptive_guardrail_digest import AdaptiveGuardrailDigest
from acme_data.domains.experimentation.guardrail.cycle.scheduled_guardrail_summary import (
    classify_scheduled_guardrail_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalMetricTierStatus(StrEnum):
    """Where a seasonal metric tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalMetricTier:
    """The record of a seasonal metric tier and its current status."""

    code: str
    label: str
    external_ref: str
    ends_at: int
    partition: str
    model_id: str
    status: SeasonalMetricTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMetricTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMetricTierStatus) -> bool:
        match self.status:
            case SeasonalMetricTierStatus.OPEN:
                return next_ == SeasonalMetricTierStatus.IN_REVIEW or next_ == SeasonalMetricTierStatus.RESOLVED
            case SeasonalMetricTierStatus.IN_REVIEW:
                return next_ == SeasonalMetricTierStatus.RESOLVED
            case SeasonalMetricTierStatus.RESOLVED:
                match next_:
                    case SeasonalMetricTierStatus.REOPENED | SeasonalMetricTierStatus.ARCHIVED:
                        return True
                return False
            case SeasonalMetricTierStatus.REOPENED:
                match next_:
                    case SeasonalMetricTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMetricTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal metric tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> SeasonalMetricTier:
        return SeasonalMetricTier(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            partition=self.partition,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_metric_tier(code: str, label: str) -> SeasonalMetricTier:
    """Starts a seasonal metric tier in status open."""
    return SeasonalMetricTier(
        code=code,
        label=label,
        external_ref="",
        ends_at=0,
        partition="",
        model_id="",
        status=SeasonalMetricTierStatus.OPEN,
    )


class SeasonalMetricTierRule(Protocol):
    """A rule a seasonal metric tier must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMetricTier) -> list[str]: ...


@dataclass
class SeasonalMetricTierEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMetricTier) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMetricTierCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMetricTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMetricTierPartitionLengthRule:
    max_length: int

    def check(self, item: SeasonalMetricTier) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMetricTierRequiredLabelRule:
    message: str

    def check(self, item: SeasonalMetricTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricTierLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalMetricTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMetricTierValidator:
    """Runs every rule of a seasonal metric tier."""

    rules: list[SeasonalMetricTierRule]

    def validate(self, item: SeasonalMetricTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMetricTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMetricTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_metric_tier_validator() -> SeasonalMetricTierValidator:
    return SeasonalMetricTierValidator(
        rules=[SeasonalMetricTierEndsAtRangeRule(min=80, max=1000), SeasonalMetricTierCodePrefixRule(prefix="Q"), SeasonalMetricTierPartitionLengthRule(max_length=86400), SeasonalMetricTierRequiredLabelRule(message="seasonal metric tier needs this field"), SeasonalMetricTierLabelLengthRule(max_length=32)],
    )


class SeasonalMetricTierStore(Protocol):
    """Keeps seasonal metric tiers by code."""

    def find(self, code: str) -> SeasonalMetricTier | None: ...

    def save(self, item: SeasonalMetricTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMetricTier]: ...


@dataclass
class MemorySeasonalMetricTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMetricTier]
    order: list[str]

    def find(self, code: str) -> SeasonalMetricTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMetricTier) -> None:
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

    def list(self) -> list[SeasonalMetricTier]:
        out: list[SeasonalMetricTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_metric_tier_store() -> SeasonalMetricTierStore:
    return MemorySeasonalMetricTierStore(items={}, order=[])


@dataclass
class CachedSeasonalMetricTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMetricTierStore
    entries: dict[str, SeasonalMetricTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMetricTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMetricTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMetricTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMetricTier]:
        return self.inner.list()


def new_cached_seasonal_metric_tier_store(
    inner: MemorySeasonalMetricTierStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMetricTierStore:
    return CachedSeasonalMetricTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMetricTierQuery:
    """Selects seasonal metric tiers. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMetricTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMetricTier]) -> list[SeasonalMetricTier]:
        matched: list[SeasonalMetricTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_metric_tiers(
    store: SeasonalMetricTierStore,
    query: SeasonalMetricTierQuery,
) -> list[SeasonalMetricTier]:
    return query.apply(store.list())


class SeasonalMetricTierStep(Protocol):
    """One step of the seasonal metric tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMetricTier, value: float) -> float: ...


@dataclass
class TieredSeasonalMetricTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMetricTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalMetricTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalMetricTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalMetricTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMetricTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalMetricTierEngine:
    """Runs the seasonal metric tier steps in order and keeps a trace of each."""

    steps: list[SeasonalMetricTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalMetricTier) -> float:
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

    def evaluate_all(self, items: list[SeasonalMetricTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_metric_tier_engine(flags: Registry) -> SeasonalMetricTierEngine:
    return SeasonalMetricTierEngine(
        steps=[TieredSeasonalMetricTierAdjuster(bounds=[2738.0, 3723.0, 9250.0], rates=[0.89, 0.92, 1.17]), FlaggedSeasonalMetricTierAdjuster(flags=flags, flag="seasonal-metric-tier-capped", percent=-0.4), CapSeasonalMetricTierAdjuster(cap=9070.0)],
        trace=[],
        floor=2.2,
        ceiling=21147.1,
    )


@dataclass
class SeasonalMetricTierReport:
    """Totals of seasonal metric tiers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_seasonal_metric_tier_report(
    title: str,
    items: list[SeasonalMetricTier],
    clock: Clock,
) -> SeasonalMetricTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalMetricTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalMetricTierWorkflow:
    """Moves seasonal metric tiers through their life cycle and keeps a journal of what it did."""

    store: SeasonalMetricTierStore
    validator: SeasonalMetricTierValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalMetricTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal metric tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMetricTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal metric tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMetricTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal metric tier {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_metric_tier_workflow(
    store: SeasonalMetricTierStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalMetricTierWorkflow:
    return SeasonalMetricTierWorkflow(
        store=store,
        validator=default_seasonal_metric_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_metric_tier_engine(flags),
    )


def seasonal_metric_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_seasonal_metric_tier_code(code: str) -> str:
    """Puts a seasonal metric tier code in its canonical SMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMT-"):
        return clean
    return f"SMT-{clean.replace(' ', '-')}"


def summarize_adaptive_guardrail_digests_for_tier(items: list[AdaptiveGuardrailDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_metric_tiers_from_digest(items: list[AdaptiveGuardrailDigest]) -> list[SeasonalMetricTier]:
    out: list[SeasonalMetricTier] = []
    for item in items:
        derived = new_seasonal_metric_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_seasonal_metric_tier(item: SeasonalMetricTier) -> str:
    return classify_scheduled_guardrail_summary(item.measured_value())
