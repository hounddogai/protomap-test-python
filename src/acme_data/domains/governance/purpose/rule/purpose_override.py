"""Purpose overrides: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.targets.tiered_consent_baseline import (
    TieredConsentBaseline,
    tiered_consent_baseline_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PurposeOverrideStatus(StrEnum):
    """Where a purpose override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PurposeOverride:
    """The record of a purpose override and its current status."""

    code: str
    name: str
    sample_rate: float
    priority: int
    phone: str
    accuracy: float
    pinned: bool
    batch_size: int
    minimum: float
    contact_email: str
    updated_at: int
    status: PurposeOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeOverrideStatus) -> bool:
        match self.status:
            case PurposeOverrideStatus.REQUESTED:
                return next_ == PurposeOverrideStatus.GRANTED or next_ == PurposeOverrideStatus.REVOKED
            case PurposeOverrideStatus.GRANTED:
                return next_ == PurposeOverrideStatus.EXPIRED
            case PurposeOverrideStatus.REVOKED:
                match next_:
                    case PurposeOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'purpose override'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.updated_at) * float(self.batch_size), 2)

    def copy(self) -> PurposeOverride:
        return PurposeOverride(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            priority=self.priority,
            phone=self.phone,
            accuracy=self.accuracy,
            pinned=self.pinned,
            batch_size=self.batch_size,
            minimum=self.minimum,
            contact_email=self.contact_email,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_purpose_override(code: str, name: str) -> PurposeOverride:
    """Starts a purpose override in status requested."""
    return PurposeOverride(
        code=code,
        name=name,
        sample_rate=0.0,
        priority=0,
        phone="",
        accuracy=0.0,
        pinned=False,
        batch_size=0,
        minimum=0.0,
        contact_email="",
        updated_at=0,
        status=PurposeOverrideStatus.REQUESTED,
    )


class PurposeOverrideRule(Protocol):
    """A rule a purpose override must pass. Check returns its problems, or none."""

    def check(self, item: PurposeOverride) -> list[str]: ...


@dataclass
class PurposeOverrideBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PurposeOverride) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeOverridePriorityRangeRule:
    min: int
    max: int

    def check(self, item: PurposeOverride) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeOverrideCodeLengthRule:
    max_length: int

    def check(self, item: PurposeOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeOverrideRequiredNameRule:
    message: str

    def check(self, item: PurposeOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeOverrideRequiredPhoneRule:
    message: str

    def check(self, item: PurposeOverride) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeOverrideValidator:
    """Runs every rule of a purpose override."""

    rules: list[PurposeOverrideRule]

    def validate(self, item: PurposeOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_override_validator() -> PurposeOverrideValidator:
    return PurposeOverrideValidator(
        rules=[PurposeOverrideBatchSizeRangeRule(min=64, max=255), PurposeOverridePriorityRangeRule(min=80, max=120), PurposeOverrideCodeLengthRule(max_length=255), PurposeOverrideRequiredNameRule(message="purpose override needs an entry"), PurposeOverrideRequiredPhoneRule(message="purpose override needs a value")],
    )


class PurposeOverrideStore(Protocol):
    """Keeps purpose overrides by code."""

    def find(self, code: str) -> PurposeOverride | None: ...

    def save(self, item: PurposeOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeOverride]: ...


@dataclass
class MemoryPurposeOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeOverride]
    order: list[str]

    def find(self, code: str) -> PurposeOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeOverride) -> None:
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

    def list(self) -> list[PurposeOverride]:
        out: list[PurposeOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_override_store() -> PurposeOverrideStore:
    return MemoryPurposeOverrideStore(items={}, order=[])


@dataclass
class CachedPurposeOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeOverrideStore
    entries: dict[str, PurposeOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeOverride]:
        return self.inner.list()


def new_cached_purpose_override_store(
    inner: MemoryPurposeOverrideStore,
    ttl: int,
    clock: Clock,
) -> PurposeOverrideStore:
    return CachedPurposeOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeOverrideQuery:
    """Selects purpose overrides. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeOverride]) -> list[PurposeOverride]:
        matched: list[PurposeOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_overrides(store: PurposeOverrideStore, query: PurposeOverrideQuery) -> list[PurposeOverride]:
    return query.apply(store.list())


class PurposeOverrideStep(Protocol):
    """One step of the purpose override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeOverride, value: float) -> float: ...


@dataclass
class MinimumPurposeOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPurposeOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NamePurposeOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PurposeOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PurposeOverrideSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: PurposeOverride, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredPurposeOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPurposeOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PurposeOverrideEngine:
    """Runs the purpose override steps in order and keeps a trace of each."""

    steps: list[PurposeOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeOverride) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PurposeOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_override_engine() -> PurposeOverrideEngine:
    return PurposeOverrideEngine(
        steps=[MinimumPurposeOverrideAdjuster(minimum=49.8), PercentPurposeOverrideAdjuster(percent=13.6), NamePurposeOverrideAdjuster(factors={"north": 1.3, "central": 1.18, "online": 0.83}), PurposeOverrideSampleRateOffsetAdjuster(weight=0.24), TieredPurposeOverrideAdjuster(bounds=[6389.0, 9484.0], rates=[1.02, 1.1]), RoundingPurposeOverrideAdjuster(step=5.0)],
        trace=[],
        floor=3.7,
        ceiling=64116.3,
    )


@dataclass
class PurposeOverrideView:
    """How screens and exports show a purpose override."""

    code: str
    name: str
    sample_rate_text: str
    priority: str
    phone_text: str
    accuracy: str
    pinned: str
    batch_size: str
    minimum_text: str
    contact_email_text: str
    updated_at: str
    status_label: str


def to_purpose_override_view(item: PurposeOverride) -> PurposeOverrideView:
    return PurposeOverrideView(
        code=item.code,
        name=truncate(item.name, 64),
        sample_rate_text=format(item.sample_rate, ".2f"),
        priority=str(item.priority),
        phone_text=truncate(item.phone, 120),
        accuracy=format(item.accuracy, ".2f"),
        pinned=f"{item.pinned}",
        batch_size=str(item.batch_size),
        minimum_text=format(item.minimum, ".2f"),
        contact_email_text=item.contact_email,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_override_views(items: list[PurposeOverride]) -> list[PurposeOverrideView]:
    views: list[PurposeOverrideView] = []
    for item in items:
        views.append(to_purpose_override_view(item))
    return views


def sum_purpose_override_view(view: PurposeOverrideView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_priority = int(view.priority)
    parsed_accuracy = float(view.accuracy)
    return parsed_sample_rate + float(parsed_priority) + parsed_accuracy


@dataclass
class PurposeOverrideManager:
    """Moves purpose overrides through their life cycle and keeps a journal of what it did."""

    store: PurposeOverrideStore
    validator: PurposeOverrideValidator
    clock: Clock
    journal: list[str]
    engine: PurposeOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose override {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose override {code} not found")
        result = self.engine.compute(item)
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


def new_purpose_override_manager(store: PurposeOverrideStore, clock: Clock) -> PurposeOverrideManager:
    return PurposeOverrideManager(
        store=store,
        validator=default_purpose_override_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_override_engine(),
    )


def classify_purpose_override(score: float) -> str:
    """Names the band a purpose override score falls in."""
    if score < 29.0:
        return "minimal"
    if score < 60.2:
        return "watch"
    if score < 62.3:
        return "ok"
    if score < 68.8:
        return "medium"
    return "high"


def merge_purpose_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_consent_baselines_for_override(items: list[TieredConsentBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_purpose_overrides_from_baseline(items: list[TieredConsentBaseline]) -> list[PurposeOverride]:
    out: list[PurposeOverride] = []
    for item in items:
        derived = new_purpose_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_purpose_override(item: PurposeOverride) -> float:
    return tiered_consent_baseline_weight(3, True)
