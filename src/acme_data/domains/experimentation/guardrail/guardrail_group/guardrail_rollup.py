"""Guardrail rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.override_item.rolling_variant_estimate import RollingVariantEstimate
from acme_data.domains.experimentation.variant.override_item.variant_reservation import (
    normalize_variant_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GuardrailRollupStatus(StrEnum):
    """Where a guardrail rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GuardrailRollup:
    """A guardrail rollup as the guardrail team keeps it."""

    code: str
    label: str
    column: str
    updated_at: int
    checksum: str
    segment: str
    owner_id: str
    retries: int
    status: GuardrailRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailRollupStatus) -> bool:
        match self.status:
            case GuardrailRollupStatus.CREATED:
                match next_:
                    case GuardrailRollupStatus.PUBLISHED:
                        return True
                return False
            case GuardrailRollupStatus.VALIDATED:
                match next_:
                    case GuardrailRollupStatus.PUBLISHED | GuardrailRollupStatus.RETIRED:
                        return True
                return False
            case GuardrailRollupStatus.PUBLISHED:
                return next_ == GuardrailRollupStatus.RETIRED
        return False

    def move_to(self, next_: GuardrailRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.updated_at) - float(self.retries), 2)

    def copy(self) -> GuardrailRollup:
        return GuardrailRollup(
            code=self.code,
            label=self.label,
            column=self.column,
            updated_at=self.updated_at,
            checksum=self.checksum,
            segment=self.segment,
            owner_id=self.owner_id,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_guardrail_rollup(code: str, label: str) -> GuardrailRollup:
    """Starts a guardrail rollup in status created."""
    return GuardrailRollup(
        code=code,
        label=label,
        column="",
        updated_at=0,
        checksum="",
        segment="",
        owner_id="",
        retries=0,
        status=GuardrailRollupStatus.CREATED,
    )


class GuardrailRollupRule(Protocol):
    """A rule a guardrail rollup must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailRollup) -> list[str]: ...


@dataclass
class GuardrailRollupRetriesRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailRollup) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class GuardrailRollupChecksumLengthRule:
    max_length: int

    def check(self, item: GuardrailRollup) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailRollupRequiredLabelRule:
    message: str

    def check(self, item: GuardrailRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailRollupValidator:
    """Runs every rule of a guardrail rollup."""

    rules: list[GuardrailRollupRule]

    def validate(self, item: GuardrailRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_rollup_validator() -> GuardrailRollupValidator:
    return GuardrailRollupValidator(
        rules=[GuardrailRollupRetriesRangeRule(min=32, max=80), GuardrailRollupChecksumLengthRule(max_length=32), GuardrailRollupRequiredLabelRule(message="guardrail rollup needs this field")],
    )


class GuardrailRollupStore(Protocol):
    """Keeps guardrail rollups by code."""

    def find(self, code: str) -> GuardrailRollup | None: ...

    def save(self, item: GuardrailRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailRollup]: ...


@dataclass
class MemoryGuardrailRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailRollup]
    order: list[str]

    def find(self, code: str) -> GuardrailRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailRollup) -> None:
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

    def list(self) -> list[GuardrailRollup]:
        out: list[GuardrailRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_rollup_store() -> GuardrailRollupStore:
    return MemoryGuardrailRollupStore(items={}, order=[])


@dataclass
class CachedGuardrailRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailRollupStore
    entries: dict[str, GuardrailRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailRollup]:
        return self.inner.list()


def new_cached_guardrail_rollup_store(
    inner: MemoryGuardrailRollupStore,
    ttl: int,
    clock: Clock,
) -> GuardrailRollupStore:
    return CachedGuardrailRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailRollupQuery:
    """Selects guardrail rollups. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailRollup]) -> list[GuardrailRollup]:
        matched: list[GuardrailRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_rollups(store: GuardrailRollupStore, query: GuardrailRollupQuery) -> list[GuardrailRollup]:
    return query.apply(store.list())


class GuardrailRollupAdjuster(Protocol):
    """One step of the guardrail rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailRollup, value: float) -> float: ...


@dataclass
class PercentGuardrailRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGuardrailRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GuardrailRollupEngine:
    """Runs the guardrail rollup steps in order and keeps a trace of each."""

    steps: list[GuardrailRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailRollup) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_rollup_engine() -> GuardrailRollupEngine:
    return GuardrailRollupEngine(
        steps=[PercentGuardrailRollupAdjuster(percent=17.6), TieredGuardrailRollupAdjuster(bounds=[3929.0, 9307.0], rates=[1.05, 1.16]), MinimumGuardrailRollupAdjuster(minimum=22.9)],
        trace=[],
        floor=3.1,
        ceiling=9023.1,
    )


@dataclass
class GuardrailRollupView:
    """How screens and exports show a guardrail rollup."""

    code_text: str
    label: str
    column: str
    updated_at: str
    checksum: str
    segment: str
    owner_id: str
    retries: str
    status_label: str


def to_guardrail_rollup_view(item: GuardrailRollup) -> GuardrailRollupView:
    return GuardrailRollupView(
        code_text=item.code,
        label=item.label,
        column=truncate(item.column, 40),
        updated_at=str(item.updated_at),
        checksum=truncate(item.checksum, 40),
        segment=truncate(item.segment, 80),
        owner_id=item.owner_id,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_rollup_views(items: list[GuardrailRollup]) -> list[GuardrailRollupView]:
    views: list[GuardrailRollupView] = []
    for item in items:
        views.append(to_guardrail_rollup_view(item))
    return views


def sum_guardrail_rollup_view(view: GuardrailRollupView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_retries = int(view.retries)
    return float(parsed_updated_at) + float(parsed_retries)


@dataclass
class GuardrailRollupWorkflow:
    """Moves guardrail rollups through their life cycle and keeps a journal of what it did."""

    store: GuardrailRollupStore
    validator: GuardrailRollupValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailRollupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailRollupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail rollup {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_guardrail_rollup_workflow(store: GuardrailRollupStore, clock: Clock) -> GuardrailRollupWorkflow:
    return GuardrailRollupWorkflow(
        store=store,
        validator=default_guardrail_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_rollup_engine(),
    )


def classify_guardrail_rollup(score: float) -> str:
    """Names the band a guardrail rollup score falls in."""
    if score < 4.8:
        return "medium"
    if score < 70.8:
        return "elevated"
    return "minimal"


def guardrail_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_guardrail_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_guardrail_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_variant_estimates_for_rollup(items: list[RollingVariantEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_guardrail_rollups_from_estimate(items: list[RollingVariantEstimate]) -> list[GuardrailRollup]:
    out: list[GuardrailRollup] = []
    for item in items:
        derived = new_guardrail_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_guardrail_rollup(item: GuardrailRollup) -> str:
    return normalize_variant_reservation_code(item.code)
