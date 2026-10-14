"""Quarantine variances: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_template.manual_check_run_template import (
    ManualCheckRunTemplate,
    manual_check_run_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class QuarantineVarianceStatus(StrEnum):
    """Where a quarantine variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QuarantineVariance:
    """The record of a quarantine variance and its current status."""

    code: str
    title: str
    contact_email: str
    phone: str
    ratio: float
    status: QuarantineVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QuarantineVarianceStatus) -> bool:
        match self.status:
            case QuarantineVarianceStatus.PROPOSED:
                match next_:
                    case QuarantineVarianceStatus.APPROVED:
                        return True
                return False
            case QuarantineVarianceStatus.APPROVED:
                return next_ == QuarantineVarianceStatus.REJECTED or next_ == QuarantineVarianceStatus.WITHDRAWN
            case QuarantineVarianceStatus.REJECTED:
                match next_:
                    case QuarantineVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> QuarantineVariance:
        return QuarantineVariance(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            phone=self.phone,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_variance(code: str, title: str) -> QuarantineVariance:
    """Starts a quarantine variance in status proposed."""
    return QuarantineVariance(
        code=code,
        title=title,
        contact_email="",
        phone="",
        ratio=0.0,
        status=QuarantineVarianceStatus.PROPOSED,
    )


class QuarantineVarianceRule(Protocol):
    """A rule a quarantine variance must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineVariance) -> list[str]: ...


@dataclass
class QuarantineVarianceCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineVarianceContactEmailLengthRule:
    max_length: int

    def check(self, item: QuarantineVariance) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineVarianceRequiredCodeRule:
    message: str

    def check(self, item: QuarantineVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineVarianceTitleLengthRule:
    max_length: int

    def check(self, item: QuarantineVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineVarianceCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineVarianceRatioRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineVariance) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineVarianceValidator:
    """Runs every rule of a quarantine variance."""

    rules: list[QuarantineVarianceRule]

    def validate(self, item: QuarantineVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_variance_validator() -> QuarantineVarianceValidator:
    return QuarantineVarianceValidator(
        rules=[QuarantineVarianceCodePrefixRule(prefix="OPS"), QuarantineVarianceContactEmailLengthRule(max_length=32), QuarantineVarianceRequiredCodeRule(message="quarantine variance needs an entry"), QuarantineVarianceTitleLengthRule(max_length=255), QuarantineVarianceCodeLengthRule(max_length=3600), QuarantineVarianceRatioRangeRule(min=0.3, max=2427.7)],
    )


class QuarantineVarianceStore(Protocol):
    """Keeps quarantine variances by code."""

    def find(self, code: str) -> QuarantineVariance | None: ...

    def save(self, item: QuarantineVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineVariance]: ...


@dataclass
class MemoryQuarantineVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineVariance]
    order: list[str]

    def find(self, code: str) -> QuarantineVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineVariance) -> None:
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

    def list(self) -> list[QuarantineVariance]:
        out: list[QuarantineVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_variance_store() -> QuarantineVarianceStore:
    return MemoryQuarantineVarianceStore(items={}, order=[])


@dataclass
class CachedQuarantineVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineVarianceStore
    entries: dict[str, QuarantineVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineVariance]:
        return self.inner.list()


def new_cached_quarantine_variance_store(
    inner: MemoryQuarantineVarianceStore,
    ttl: int,
    clock: Clock,
) -> QuarantineVarianceStore:
    return CachedQuarantineVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineVarianceQuery:
    """Selects quarantine variances. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineVariance]) -> list[QuarantineVariance]:
        matched: list[QuarantineVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_variances(
    store: QuarantineVarianceStore,
    query: QuarantineVarianceQuery,
) -> list[QuarantineVariance]:
    return query.apply(store.list())


class QuarantineVarianceStep(Protocol):
    """One step of the quarantine variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineVariance, value: float) -> float: ...


@dataclass
class TieredQuarantineVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QuarantineVarianceRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: QuarantineVariance, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class CapQuarantineVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QuarantineVarianceEngine:
    """Runs the quarantine variance steps in order and keeps a trace of each."""

    steps: list[QuarantineVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineVariance) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_variance_engine() -> QuarantineVarianceEngine:
    return QuarantineVarianceEngine(
        steps=[TieredQuarantineVarianceAdjuster(bounds=[368.0, 2920.0], rates=[1.03, 1.08]), QuarantineVarianceRatioOffsetAdjuster(weight=1.99), CapQuarantineVarianceAdjuster(cap=4414.0)],
        trace=[],
        floor=3.5,
        ceiling=37743.8,
    )


def quarantine_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_quarantine_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_manual_check_run_templates_for_variance(items: list[ManualCheckRunTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_quarantine_variances_from_template(items: list[ManualCheckRunTemplate]) -> list[QuarantineVariance]:
    out: list[QuarantineVariance] = []
    for item in items:
        derived = new_quarantine_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_quarantine_variance(item: QuarantineVariance) -> str:
    return manual_check_run_template_bucket(item.measured_value())
