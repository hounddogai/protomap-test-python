"""Weighted budget bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.chargeback_policy.capped_chargeback_audit import CappedChargebackAudit
from acme_data.domains.costops.chargeback.chargeback_policy.fallback_chargeback_reservation import (
    normalize_fallback_chargeback_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class WeightedBudgetBundleStatus(StrEnum):
    """Where a weighted budget bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedBudgetBundle:
    """A weighted budget bundle. Its code is unique within a tenant."""

    code: str
    label: str
    capacity: int
    phone: str
    retries: int
    channel: str
    source: str
    status: WeightedBudgetBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBudgetBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedBudgetBundleStatus) -> bool:
        match self.status:
            case WeightedBudgetBundleStatus.CREATED:
                return next_ == WeightedBudgetBundleStatus.RETIRED
            case WeightedBudgetBundleStatus.VALIDATED:
                return next_ == WeightedBudgetBundleStatus.PUBLISHED or next_ == WeightedBudgetBundleStatus.RETIRED
            case WeightedBudgetBundleStatus.PUBLISHED:
                return next_ == WeightedBudgetBundleStatus.RETIRED
        return False

    def move_to(self, next_: WeightedBudgetBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted budget bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) + float(self.retries), 2)

    def copy(self) -> WeightedBudgetBundle:
        return WeightedBudgetBundle(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            phone=self.phone,
            retries=self.retries,
            channel=self.channel,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_budget_bundle(code: str, label: str) -> WeightedBudgetBundle:
    """Starts a weighted budget bundle in status created."""
    return WeightedBudgetBundle(
        code=code,
        label=label,
        capacity=0,
        phone="",
        retries=0,
        channel="",
        source="",
        status=WeightedBudgetBundleStatus.CREATED,
    )


class WeightedBudgetBundleRule(Protocol):
    """A rule a weighted budget bundle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedBudgetBundle) -> list[str]: ...


@dataclass
class WeightedBudgetBundlePhoneLengthRule:
    max_length: int

    def check(self, item: WeightedBudgetBundle) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBudgetBundleChannelLengthRule:
    max_length: int

    def check(self, item: WeightedBudgetBundle) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBudgetBundleRequiredPhoneRule:
    message: str

    def check(self, item: WeightedBudgetBundle) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBudgetBundleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedBudgetBundle) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedBudgetBundleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedBudgetBundle) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class WeightedBudgetBundleValidator:
    """Runs every rule of a weighted budget bundle."""

    rules: list[WeightedBudgetBundleRule]

    def validate(self, item: WeightedBudgetBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedBudgetBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedBudgetBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_budget_bundle_validator() -> WeightedBudgetBundleValidator:
    return WeightedBudgetBundleValidator(
        rules=[WeightedBudgetBundlePhoneLengthRule(max_length=32), WeightedBudgetBundleChannelLengthRule(max_length=32), WeightedBudgetBundleRequiredPhoneRule(message="weighted budget bundle needs this field"), WeightedBudgetBundleRetriesRangeRule(min=16, max=3600), WeightedBudgetBundleCapacityRangeRule(min=80, max=3600)],
    )


class WeightedBudgetBundleStore(Protocol):
    """Keeps weighted budget bundles by code."""

    def find(self, code: str) -> WeightedBudgetBundle | None: ...

    def save(self, item: WeightedBudgetBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedBudgetBundle]: ...


@dataclass
class MemoryWeightedBudgetBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedBudgetBundle]
    order: list[str]

    def find(self, code: str) -> WeightedBudgetBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedBudgetBundle) -> None:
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

    def list(self) -> list[WeightedBudgetBundle]:
        out: list[WeightedBudgetBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_budget_bundle_store() -> WeightedBudgetBundleStore:
    return MemoryWeightedBudgetBundleStore(items={}, order=[])


@dataclass
class CachedWeightedBudgetBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedBudgetBundleStore
    entries: dict[str, WeightedBudgetBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedBudgetBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedBudgetBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedBudgetBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedBudgetBundle]:
        return self.inner.list()


def new_cached_weighted_budget_bundle_store(
    inner: MemoryWeightedBudgetBundleStore,
    ttl: int,
    clock: Clock,
) -> WeightedBudgetBundleStore:
    return CachedWeightedBudgetBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedBudgetBundleQuery:
    """Selects weighted budget bundles. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedBudgetBundle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedBudgetBundle]) -> list[WeightedBudgetBundle]:
        matched: list[WeightedBudgetBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_budget_bundles(
    store: WeightedBudgetBundleStore,
    query: WeightedBudgetBundleQuery,
) -> list[WeightedBudgetBundle]:
    return query.apply(store.list())


class WeightedBudgetBundleFactor(Protocol):
    """One step of the weighted budget bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedBudgetBundle, value: float) -> float: ...


@dataclass
class FlaggedWeightedBudgetBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedBudgetBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedBudgetBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedBudgetBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelWeightedBudgetBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedBudgetBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedBudgetBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedBudgetBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedBudgetBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedBudgetBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedBudgetBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedBudgetBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedBudgetBundleEngine:
    """Runs the weighted budget bundle steps in order and keeps a trace of each."""

    steps: list[WeightedBudgetBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedBudgetBundle) -> float:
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

    def evaluate_all(self, items: list[WeightedBudgetBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_budget_bundle_engine(flags: Registry) -> WeightedBudgetBundleEngine:
    return WeightedBudgetBundleEngine(
        steps=[FlaggedWeightedBudgetBundleAdjuster(flags=flags, flag="weighted-budget-bundle-pending", percent=6.8), MinimumWeightedBudgetBundleAdjuster(minimum=14.1), ChannelWeightedBudgetBundleAdjuster(factors={"east": 0.88, "west": 0.99}), TieredWeightedBudgetBundleAdjuster(bounds=[2020.0, 2226.0, 5460.0, 9437.0], rates=[0.82, 1.07, 1.01, 1.12]), RoundingWeightedBudgetBundleAdjuster(step=0.25), CapWeightedBudgetBundleAdjuster(cap=40764.0)],
        trace=[],
        floor=1.2,
        ceiling=26711.8,
    )


@dataclass
class WeightedBudgetBundleView:
    """How screens and exports show a weighted budget bundle."""

    code: str
    label: str
    capacity: str
    phone_text: str
    retries: str
    channel: str
    source: str
    status_label: str


def to_weighted_budget_bundle_view(item: WeightedBudgetBundle) -> WeightedBudgetBundleView:
    return WeightedBudgetBundleView(
        code=item.code,
        label=truncate(item.label, 40),
        capacity=str(item.capacity),
        phone_text=truncate(item.phone, 80),
        retries=str(item.retries),
        channel=item.channel,
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_budget_bundle_views(items: list[WeightedBudgetBundle]) -> list[WeightedBudgetBundleView]:
    views: list[WeightedBudgetBundleView] = []
    for item in items:
        views.append(to_weighted_budget_bundle_view(item))
    return views


def sum_weighted_budget_bundle_view(view: WeightedBudgetBundleView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_retries = int(view.retries)
    return float(parsed_capacity) + float(parsed_retries)


@dataclass
class WeightedBudgetBundleDesk:
    """Moves weighted budget bundles through their life cycle and keeps a journal of what it did."""

    store: WeightedBudgetBundleStore
    validator: WeightedBudgetBundleValidator
    clock: Clock
    journal: list[str]
    engine: WeightedBudgetBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted budget bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedBudgetBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted budget bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedBudgetBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted budget bundle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_weighted_budget_bundle_desk(
    store: WeightedBudgetBundleStore,
    clock: Clock,
    flags: Registry,
) -> WeightedBudgetBundleDesk:
    return WeightedBudgetBundleDesk(
        store=store,
        validator=default_weighted_budget_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_budget_bundle_engine(flags),
    )


def weighted_budget_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48073.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48073.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_budget_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_budget_bundle_code(code: str) -> str:
    """Puts a weighted budget bundle code in its canonical WBB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WBB-"):
        return clean
    return f"WBB-{clean.replace(' ', '-')}"


def weighted_budget_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_chargeback_audits_for_bundle(items: list[CappedChargebackAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_weighted_budget_bundles_from_audit(items: list[CappedChargebackAudit]) -> list[WeightedBudgetBundle]:
    out: list[WeightedBudgetBundle] = []
    for item in items:
        derived = new_weighted_budget_bundle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_weighted_budget_bundle(item: WeightedBudgetBundle) -> str:
    return normalize_fallback_chargeback_reservation_code(item.code)
