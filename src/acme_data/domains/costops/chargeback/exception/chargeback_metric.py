"""Chargeback metrics: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.variance.budget_override import normalize_budget_override_code
from acme_data.domains.costops.budget.variance.lenient_budget_variance import LenientBudgetVariance
from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_entry import (
    normalize_warehouse_credit_entry_code,
)
from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_notice import WarehouseCreditNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ChargebackMetricStatus(StrEnum):
    """Where a chargeback metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ChargebackMetric:
    """A chargeback metric. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    weight: float
    attempts: int
    capacity: int
    contact_email: str
    status: ChargebackMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ChargebackMetricStatus) -> bool:
        match self.status:
            case ChargebackMetricStatus.OPEN:
                match next_:
                    case ChargebackMetricStatus.REOPENED | ChargebackMetricStatus.ARCHIVED:
                        return True
                return False
            case ChargebackMetricStatus.IN_REVIEW:
                match next_:
                    case ChargebackMetricStatus.RESOLVED | ChargebackMetricStatus.ARCHIVED:
                        return True
                return False
            case ChargebackMetricStatus.RESOLVED:
                match next_:
                    case ChargebackMetricStatus.REOPENED | ChargebackMetricStatus.ARCHIVED:
                        return True
                return False
            case ChargebackMetricStatus.REOPENED:
                match next_:
                    case ChargebackMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'chargeback metric'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.attempts) - float(self.capacity), 2)

    def copy(self) -> ChargebackMetric:
        return ChargebackMetric(
            code=self.code,
            label=self.label,
            partition=self.partition,
            weight=self.weight,
            attempts=self.attempts,
            capacity=self.capacity,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_metric(code: str, label: str) -> ChargebackMetric:
    """Starts a chargeback metric in status open."""
    return ChargebackMetric(
        code=code,
        label=label,
        partition="",
        weight=0.0,
        attempts=0,
        capacity=0,
        contact_email="",
        status=ChargebackMetricStatus.OPEN,
    )


class ChargebackMetricRule(Protocol):
    """A rule a chargeback metric must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackMetric) -> list[str]: ...


@dataclass
class ChargebackMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class ChargebackMetricContactEmailLengthRule:
    max_length: int

    def check(self, item: ChargebackMetric) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackMetricLabelLengthRule:
    max_length: int

    def check(self, item: ChargebackMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackMetricRequiredLabelRule:
    message: str

    def check(self, item: ChargebackMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackMetricWeightRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackMetric) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackMetricValidator:
    """Runs every rule of a chargeback metric."""

    rules: list[ChargebackMetricRule]

    def validate(self, item: ChargebackMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_metric_validator() -> ChargebackMetricValidator:
    return ChargebackMetricValidator(
        rules=[ChargebackMetricAllowedCodeRule(allowed=["batched", "strict", "scheduled"]), ChargebackMetricContactEmailLengthRule(max_length=120), ChargebackMetricLabelLengthRule(max_length=16), ChargebackMetricRequiredLabelRule(message="chargeback metric needs a value"), ChargebackMetricWeightRangeRule(min=9.7, max=4755.7)],
    )


class ChargebackMetricStore(Protocol):
    """Keeps chargeback metrics by code."""

    def find(self, code: str) -> ChargebackMetric | None: ...

    def save(self, item: ChargebackMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackMetric]: ...


@dataclass
class MemoryChargebackMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackMetric]
    order: list[str]

    def find(self, code: str) -> ChargebackMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackMetric) -> None:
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

    def list(self) -> list[ChargebackMetric]:
        out: list[ChargebackMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_metric_store() -> ChargebackMetricStore:
    return MemoryChargebackMetricStore(items={}, order=[])


@dataclass
class CachedChargebackMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackMetricStore
    entries: dict[str, ChargebackMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackMetric]:
        return self.inner.list()


def new_cached_chargeback_metric_store(
    inner: MemoryChargebackMetricStore,
    ttl: int,
    clock: Clock,
) -> ChargebackMetricStore:
    return CachedChargebackMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackMetricQuery:
    """Selects chargeback metrics. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackMetric]) -> list[ChargebackMetric]:
        matched: list[ChargebackMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_metrics(store: ChargebackMetricStore, query: ChargebackMetricQuery) -> list[ChargebackMetric]:
    return query.apply(store.list())


class ChargebackMetricAdjuster(Protocol):
    """One step of the chargeback metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackMetric, value: float) -> float: ...


@dataclass
class PercentChargebackMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapChargebackMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingChargebackMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChargebackMetricWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ChargebackMetric, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredChargebackMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackMetricEngine:
    """Runs the chargeback metric steps in order and keeps a trace of each."""

    steps: list[ChargebackMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackMetric) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ChargebackMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_metric_engine() -> ChargebackMetricEngine:
    return ChargebackMetricEngine(
        steps=[PercentChargebackMetricAdjuster(percent=20.7), CapChargebackMetricAdjuster(cap=36085.0), RoundingChargebackMetricAdjuster(step=0.5), ChargebackMetricWeightOffsetAdjuster(weight=0.03), TieredChargebackMetricAdjuster(bounds=[92.0, 843.0, 8680.0], rates=[0.86, 1.16, 1.09])],
        trace=[],
        floor=4.7,
        ceiling=99851.1,
    )


@dataclass
class ChargebackMetricView:
    """How screens and exports show a chargeback metric."""

    code: str
    label: str
    partition_text: str
    weight: str
    attempts: str
    capacity: str
    contact_email: str
    status_label: str


def to_chargeback_metric_view(item: ChargebackMetric) -> ChargebackMetricView:
    return ChargebackMetricView(
        code=item.code,
        label=item.label,
        partition_text=item.partition,
        weight=format(item.weight, ".2f"),
        attempts=str(item.attempts),
        capacity=str(item.capacity),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_metric_views(items: list[ChargebackMetric]) -> list[ChargebackMetricView]:
    views: list[ChargebackMetricView] = []
    for item in items:
        views.append(to_chargeback_metric_view(item))
    return views


def sum_chargeback_metric_view(view: ChargebackMetricView) -> float:
    parsed_weight = float(view.weight)
    parsed_attempts = int(view.attempts)
    parsed_capacity = int(view.capacity)
    return parsed_weight + float(parsed_attempts) + float(parsed_capacity)


def chargeback_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def chargeback_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_chargeback_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_chargeback_metric_code(code: str) -> str:
    """Puts a chargeback metric code in its canonical CM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CM-"):
        return clean
    return f"CM-{clean.replace(' ', '-')}"


def summarize_warehouse_credit_notices_for_metric(items: list[WarehouseCreditNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_chargeback_metrics_from_notice(items: list[WarehouseCreditNotice]) -> list[ChargebackMetric]:
    out: list[ChargebackMetric] = []
    for item in items:
        derived = new_chargeback_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_chargeback_metric(item: ChargebackMetric) -> str:
    return normalize_warehouse_credit_entry_code(item.code)


def summarize_lenient_budget_variances_for_metric(items: list[LenientBudgetVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_chargeback_metrics_from_variance(items: list[LenientBudgetVariance]) -> list[ChargebackMetric]:
    out: list[ChargebackMetric] = []
    for item in items:
        derived = new_chargeback_metric(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_chargeback_metric(item: ChargebackMetric) -> str:
    return normalize_budget_override_code(item.code)
