"""Legacy guardrail adjustments: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.bundle.batched_variant_bundle import batched_variant_bundle_bucket
from acme_data.domains.experimentation.variant.bundle.capped_variant_plan import CappedVariantPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyGuardrailAdjustmentStatus(StrEnum):
    """Where a legacy guardrail adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyGuardrailAdjustment:
    """A legacy guardrail adjustment as the guardrail team keeps it."""

    code: str
    title: str
    starts_at: int
    ends_at: int
    sample_rate: float
    window_days: int
    status: LegacyGuardrailAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGuardrailAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyGuardrailAdjustmentStatus) -> bool:
        match self.status:
            case LegacyGuardrailAdjustmentStatus.OPEN:
                match next_:
                    case LegacyGuardrailAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case LegacyGuardrailAdjustmentStatus.IN_REVIEW:
                return next_ == LegacyGuardrailAdjustmentStatus.REOPENED or next_ == LegacyGuardrailAdjustmentStatus.ARCHIVED
            case LegacyGuardrailAdjustmentStatus.RESOLVED:
                match next_:
                    case LegacyGuardrailAdjustmentStatus.REOPENED:
                        return True
                return False
            case LegacyGuardrailAdjustmentStatus.REOPENED:
                match next_:
                    case LegacyGuardrailAdjustmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyGuardrailAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy guardrail adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.starts_at), 2)

    def copy(self) -> LegacyGuardrailAdjustment:
        return LegacyGuardrailAdjustment(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_guardrail_adjustment(code: str, title: str) -> LegacyGuardrailAdjustment:
    """Starts a legacy guardrail adjustment in status open."""
    return LegacyGuardrailAdjustment(
        code=code,
        title=title,
        starts_at=0,
        ends_at=0,
        sample_rate=0.0,
        window_days=0,
        status=LegacyGuardrailAdjustmentStatus.OPEN,
    )


class LegacyGuardrailAdjustmentRule(Protocol):
    """A rule a legacy guardrail adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyGuardrailAdjustment) -> list[str]: ...


@dataclass
class LegacyGuardrailAdjustmentWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyGuardrailAdjustment) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyGuardrailAdjustmentWindowRule:
    max_span: int

    def check(self, item: LegacyGuardrailAdjustment) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class LegacyGuardrailAdjustmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyGuardrailAdjustment) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyGuardrailAdjustmentValidator:
    """Runs every rule of a legacy guardrail adjustment."""

    rules: list[LegacyGuardrailAdjustmentRule]

    def validate(self, item: LegacyGuardrailAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyGuardrailAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyGuardrailAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_guardrail_adjustment_validator() -> LegacyGuardrailAdjustmentValidator:
    return LegacyGuardrailAdjustmentValidator(
        rules=[LegacyGuardrailAdjustmentWindowDaysRangeRule(min=120, max=255), LegacyGuardrailAdjustmentWindowRule(max_span=32), LegacyGuardrailAdjustmentStartsAtRangeRule(min=32, max=64)],
    )


class LegacyGuardrailAdjustmentStore(Protocol):
    """Keeps legacy guardrail adjustments by code."""

    def find(self, code: str) -> LegacyGuardrailAdjustment | None: ...

    def save(self, item: LegacyGuardrailAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGuardrailAdjustment]: ...


@dataclass
class MemoryLegacyGuardrailAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGuardrailAdjustment]
    order: list[str]

    def find(self, code: str) -> LegacyGuardrailAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGuardrailAdjustment) -> None:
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

    def list(self) -> list[LegacyGuardrailAdjustment]:
        out: list[LegacyGuardrailAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_guardrail_adjustment_store() -> LegacyGuardrailAdjustmentStore:
    return MemoryLegacyGuardrailAdjustmentStore(items={}, order=[])


@dataclass
class CachedLegacyGuardrailAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGuardrailAdjustmentStore
    entries: dict[str, LegacyGuardrailAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGuardrailAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGuardrailAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGuardrailAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGuardrailAdjustment]:
        return self.inner.list()


def new_cached_legacy_guardrail_adjustment_store(
    inner: MemoryLegacyGuardrailAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyGuardrailAdjustmentStore:
    return CachedLegacyGuardrailAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGuardrailAdjustmentQuery:
    """Selects legacy guardrail adjustments. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGuardrailAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGuardrailAdjustment]) -> list[LegacyGuardrailAdjustment]:
        matched: list[LegacyGuardrailAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_guardrail_adjustments(
    store: LegacyGuardrailAdjustmentStore,
    query: LegacyGuardrailAdjustmentQuery,
) -> list[LegacyGuardrailAdjustment]:
    return query.apply(store.list())


class LegacyGuardrailAdjustmentModifier(Protocol):
    """One step of the legacy guardrail adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyGuardrailAdjustment, value: float) -> float: ...


@dataclass
class RoundingLegacyGuardrailAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyGuardrailAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyGuardrailAdjustmentEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LegacyGuardrailAdjustment, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentLegacyGuardrailAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyGuardrailAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyGuardrailAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyGuardrailAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyGuardrailAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyGuardrailAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyGuardrailAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyGuardrailAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyGuardrailAdjustmentEngine:
    """Runs the legacy guardrail adjustment steps in order and keeps a trace of each."""

    steps: list[LegacyGuardrailAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyGuardrailAdjustment) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyGuardrailAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_guardrail_adjustment_engine(flags: Registry) -> LegacyGuardrailAdjustmentEngine:
    return LegacyGuardrailAdjustmentEngine(
        steps=[RoundingLegacyGuardrailAdjustmentAdjuster(step=0.05), LegacyGuardrailAdjustmentEndsAtOffsetAdjuster(weight=1.66), PercentLegacyGuardrailAdjustmentAdjuster(percent=-22.6), TieredLegacyGuardrailAdjustmentAdjuster(bounds=[559.0, 2680.0, 4001.0], rates=[1.14, 1.09, 0.98]), FlaggedLegacyGuardrailAdjustmentAdjuster(flags=flags, flag="legacy-guardrail-adjustment-fallback", percent=-7.1), CapLegacyGuardrailAdjustmentAdjuster(cap=19095.0)],
        trace=[],
        floor=4.7,
        ceiling=64342.3,
    )


@dataclass
class LegacyGuardrailAdjustmentWorkflow:
    """Moves legacy guardrail adjustments through their life cycle and keeps a journal of what it did."""

    store: LegacyGuardrailAdjustmentStore
    validator: LegacyGuardrailAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: LegacyGuardrailAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy guardrail adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyGuardrailAdjustmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy guardrail adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyGuardrailAdjustmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy guardrail adjustment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_legacy_guardrail_adjustment_workflow(
    store: LegacyGuardrailAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> LegacyGuardrailAdjustmentWorkflow:
    return LegacyGuardrailAdjustmentWorkflow(
        store=store,
        validator=default_legacy_guardrail_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_guardrail_adjustment_engine(flags),
    )


def normalize_legacy_guardrail_adjustment_code(code: str) -> str:
    """Puts a legacy guardrail adjustment code in its canonical LGA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGA-"):
        return clean
    return f"LGA-{clean.replace(' ', '-')}"


def legacy_guardrail_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_guardrail_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_guardrail_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_capped_variant_plans_for_adjustment(items: list[CappedVariantPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_legacy_guardrail_adjustments_from_plan(
    items: list[CappedVariantPlan],
) -> list[LegacyGuardrailAdjustment]:
    out: list[LegacyGuardrailAdjustment] = []
    for item in items:
        derived = new_legacy_guardrail_adjustment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_legacy_guardrail_adjustment(item: LegacyGuardrailAdjustment) -> str:
    return batched_variant_bundle_bucket(item.effective_exposure())
