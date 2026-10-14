"""Fallback retention estimates: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.request.audit_request import audit_request_weight
from acme_data.domains.governance.audit.request.lenient_audit_plan import LenientAuditPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackRetentionEstimateStatus(StrEnum):
    """Where a fallback retention estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackRetentionEstimate:
    """A fallback retention estimate. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    discount: float
    expires_at: int
    threshold: float
    null_ratio: float
    label: str
    schema_version: int
    cost: float
    country: str
    status: FallbackRetentionEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRetentionEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackRetentionEstimateStatus) -> bool:
        match self.status:
            case FallbackRetentionEstimateStatus.OPEN:
                return next_ == FallbackRetentionEstimateStatus.IN_REVIEW or next_ == FallbackRetentionEstimateStatus.RESOLVED
            case FallbackRetentionEstimateStatus.IN_REVIEW:
                match next_:
                    case FallbackRetentionEstimateStatus.REOPENED | FallbackRetentionEstimateStatus.ARCHIVED:
                        return True
                return False
            case FallbackRetentionEstimateStatus.RESOLVED:
                return next_ == FallbackRetentionEstimateStatus.REOPENED
            case FallbackRetentionEstimateStatus.REOPENED:
                match next_:
                    case FallbackRetentionEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRetentionEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback retention estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(self.null_ratio * self.discount, 2)

    def copy(self) -> FallbackRetentionEstimate:
        return FallbackRetentionEstimate(
            code=self.code,
            name=self.name,
            budget=self.budget,
            discount=self.discount,
            expires_at=self.expires_at,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            label=self.label,
            schema_version=self.schema_version,
            cost=self.cost,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_retention_estimate(code: str, name: str) -> FallbackRetentionEstimate:
    """Starts a fallback retention estimate in status open."""
    return FallbackRetentionEstimate(
        code=code,
        name=name,
        budget=0.0,
        discount=0.0,
        expires_at=0,
        threshold=0.0,
        null_ratio=0.0,
        label="",
        schema_version=0,
        cost=0.0,
        country="",
        status=FallbackRetentionEstimateStatus.OPEN,
    )


class FallbackRetentionEstimateRule(Protocol):
    """A rule a fallback retention estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRetentionEstimate) -> list[str]: ...


@dataclass
class FallbackRetentionEstimateCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRetentionEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRetentionEstimateDiscountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackRetentionEstimate) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRetentionEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackRetentionEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class FallbackRetentionEstimateRequiredCodeRule:
    message: str

    def check(self, item: FallbackRetentionEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRetentionEstimateLabelLengthRule:
    max_length: int

    def check(self, item: FallbackRetentionEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRetentionEstimateValidator:
    """Runs every rule of a fallback retention estimate."""

    rules: list[FallbackRetentionEstimateRule]

    def validate(self, item: FallbackRetentionEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRetentionEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRetentionEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_retention_estimate_validator() -> FallbackRetentionEstimateValidator:
    return FallbackRetentionEstimateValidator(
        rules=[FallbackRetentionEstimateCodePrefixRule(prefix="Q"), FallbackRetentionEstimateDiscountRangeRule(min=1.2, max=3946.0), FallbackRetentionEstimateAllowedCodeRule(allowed=["weighted", "weighted", "global"]), FallbackRetentionEstimateRequiredCodeRule(message="fallback retention estimate needs a value"), FallbackRetentionEstimateLabelLengthRule(max_length=120)],
    )


class FallbackRetentionEstimateStore(Protocol):
    """Keeps fallback retention estimates by code."""

    def find(self, code: str) -> FallbackRetentionEstimate | None: ...

    def save(self, item: FallbackRetentionEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRetentionEstimate]: ...


@dataclass
class MemoryFallbackRetentionEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRetentionEstimate]
    order: list[str]

    def find(self, code: str) -> FallbackRetentionEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRetentionEstimate) -> None:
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

    def list(self) -> list[FallbackRetentionEstimate]:
        out: list[FallbackRetentionEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_retention_estimate_store() -> FallbackRetentionEstimateStore:
    return MemoryFallbackRetentionEstimateStore(items={}, order=[])


@dataclass
class CachedFallbackRetentionEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRetentionEstimateStore
    entries: dict[str, FallbackRetentionEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRetentionEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRetentionEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRetentionEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRetentionEstimate]:
        return self.inner.list()


def new_cached_fallback_retention_estimate_store(
    inner: MemoryFallbackRetentionEstimateStore,
    ttl: int,
    clock: Clock,
) -> FallbackRetentionEstimateStore:
    return CachedFallbackRetentionEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRetentionEstimateQuery:
    """Selects fallback retention estimates. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRetentionEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRetentionEstimate]) -> list[FallbackRetentionEstimate]:
        matched: list[FallbackRetentionEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_retention_estimates(
    store: FallbackRetentionEstimateStore,
    query: FallbackRetentionEstimateQuery,
) -> list[FallbackRetentionEstimate]:
    return query.apply(store.list())


class FallbackRetentionEstimateModifier(Protocol):
    """One step of the fallback retention estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRetentionEstimate, value: float) -> float: ...


@dataclass
class FallbackRetentionEstimateNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: FallbackRetentionEstimate, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingFallbackRetentionEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRetentionEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapFallbackRetentionEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRetentionEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackRetentionEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackRetentionEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackRetentionEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackRetentionEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackRetentionEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackRetentionEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackRetentionEstimateEngine:
    """Runs the fallback retention estimate steps in order and keeps a trace of each."""

    steps: list[FallbackRetentionEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackRetentionEstimate) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRetentionEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_retention_estimate_engine() -> FallbackRetentionEstimateEngine:
    return FallbackRetentionEstimateEngine(
        steps=[FallbackRetentionEstimateNullRatioOffsetAdjuster(weight=0.91), RoundingFallbackRetentionEstimateAdjuster(step=0.25), CapFallbackRetentionEstimateAdjuster(cap=24348.0), PercentFallbackRetentionEstimateAdjuster(percent=10.6), TieredFallbackRetentionEstimateAdjuster(bounds=[459.0, 5771.0, 7254.0], rates=[0.83, 1.11, 0.85]), MinimumFallbackRetentionEstimateAdjuster(minimum=24.8)],
        trace=[],
        floor=4.1,
        ceiling=11765.2,
    )


@dataclass
class FallbackRetentionEstimateReport:
    """Totals of fallback retention estimates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_fallback_retention_estimate_report(
    title: str,
    items: list[FallbackRetentionEstimate],
    clock: Clock,
) -> FallbackRetentionEstimateReport:
    groups: dict[str, list[FallbackRetentionEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackRetentionEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return FallbackRetentionEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackRetentionEstimateManager:
    """Moves fallback retention estimates through their life cycle and keeps a journal of what it did."""

    store: FallbackRetentionEstimateStore
    validator: FallbackRetentionEstimateValidator
    clock: Clock
    journal: list[str]
    engine: FallbackRetentionEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback retention estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackRetentionEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback retention estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackRetentionEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback retention estimate {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_fallback_retention_estimate_manager(
    store: FallbackRetentionEstimateStore,
    clock: Clock,
) -> FallbackRetentionEstimateManager:
    return FallbackRetentionEstimateManager(
        store=store,
        validator=default_fallback_retention_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_retention_estimate_engine(),
    )


def classify_fallback_retention_estimate(score: float) -> str:
    """Names the band a fallback retention estimate score falls in."""
    if score < 49.7:
        return "high"
    if score < 91.3:
        return "medium"
    return "minimal"


def fallback_retention_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_audit_plans_for_estimate(items: list[LenientAuditPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_fallback_retention_estimates_from_plan(items: list[LenientAuditPlan]) -> list[FallbackRetentionEstimate]:
    out: list[FallbackRetentionEstimate] = []
    for item in items:
        derived = new_fallback_retention_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_fallback_retention_estimate(item: FallbackRetentionEstimate) -> float:
    return audit_request_weight(5, True)
