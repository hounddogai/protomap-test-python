"""Metric claims: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.group.default_guardrail_segment import DefaultGuardrailSegment
from acme_data.domains.experimentation.guardrail.group.strict_guardrail_group import (
    normalize_strict_guardrail_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MetricClaimStatus(StrEnum):
    """Where a metric claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MetricClaim:
    """One metric claim, with what the planners need to act on it."""

    code: str
    title: str
    archived: bool
    segment: str
    row_count: int
    expires_at: int
    accuracy: float
    source: str
    quantity: int
    status: MetricClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MetricClaimStatus) -> bool:
        match self.status:
            case MetricClaimStatus.PROPOSED:
                match next_:
                    case MetricClaimStatus.APPROVED:
                        return True
                return False
            case MetricClaimStatus.APPROVED:
                return next_ == MetricClaimStatus.REJECTED or next_ == MetricClaimStatus.WITHDRAWN
            case MetricClaimStatus.REJECTED:
                match next_:
                    case MetricClaimStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MetricClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'metric claim'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.row_count) - self.accuracy, 2)

    def copy(self) -> MetricClaim:
        return MetricClaim(
            code=self.code,
            title=self.title,
            archived=self.archived,
            segment=self.segment,
            row_count=self.row_count,
            expires_at=self.expires_at,
            accuracy=self.accuracy,
            source=self.source,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_metric_claim(code: str, title: str) -> MetricClaim:
    """Starts a metric claim in status proposed."""
    return MetricClaim(
        code=code,
        title=title,
        archived=False,
        segment="",
        row_count=0,
        expires_at=0,
        accuracy=0.0,
        source="",
        quantity=0,
        status=MetricClaimStatus.PROPOSED,
    )


class MetricClaimRule(Protocol):
    """A rule a metric claim must pass. Check returns its problems, or none."""

    def check(self, item: MetricClaim) -> list[str]: ...


@dataclass
class MetricClaimRowCountRangeRule:
    min: int
    max: int

    def check(self, item: MetricClaim) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricClaimTitleLengthRule:
    max_length: int

    def check(self, item: MetricClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricClaimAllowedSourceRule:
    allowed: list[str]

    def check(self, item: MetricClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is too long"]
        return []


@dataclass
class MetricClaimCodeLengthRule:
    max_length: int

    def check(self, item: MetricClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricClaimRequiredCodeRule:
    message: str

    def check(self, item: MetricClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricClaimValidator:
    """Runs every rule of a metric claim."""

    rules: list[MetricClaimRule]

    def validate(self, item: MetricClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_claim_validator() -> MetricClaimValidator:
    return MetricClaimValidator(
        rules=[MetricClaimRowCountRangeRule(min=120, max=1000), MetricClaimTitleLengthRule(max_length=80), MetricClaimAllowedSourceRule(allowed=["rolling", "lenient"]), MetricClaimCodeLengthRule(max_length=32), MetricClaimRequiredCodeRule(message="metric claim needs a value")],
    )


class MetricClaimStore(Protocol):
    """Keeps metric claims by code."""

    def find(self, code: str) -> MetricClaim | None: ...

    def save(self, item: MetricClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricClaim]: ...


@dataclass
class MemoryMetricClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricClaim]
    order: list[str]

    def find(self, code: str) -> MetricClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricClaim) -> None:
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

    def list(self) -> list[MetricClaim]:
        out: list[MetricClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_claim_store() -> MetricClaimStore:
    return MemoryMetricClaimStore(items={}, order=[])


@dataclass
class CachedMetricClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricClaimStore
    entries: dict[str, MetricClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricClaim]:
        return self.inner.list()


def new_cached_metric_claim_store(inner: MemoryMetricClaimStore, ttl: int, clock: Clock) -> MetricClaimStore:
    return CachedMetricClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricClaimQuery:
    """Selects metric claims. Empty fields match all."""

    segment: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricClaim]) -> list[MetricClaim]:
        matched: list[MetricClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_claims(store: MetricClaimStore, query: MetricClaimQuery) -> list[MetricClaim]:
    return query.apply(store.list())


class MetricClaimAdjuster(Protocol):
    """One step of the metric claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricClaim, value: float) -> float: ...


@dataclass
class CapMetricClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentMetricClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: MetricClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedMetricClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMetricClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MetricClaimAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: MetricClaim, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class MetricClaimEngine:
    """Runs the metric claim steps in order and keeps a trace of each."""

    steps: list[MetricClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricClaim) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_claim_engine(flags: Registry) -> MetricClaimEngine:
    return MetricClaimEngine(
        steps=[CapMetricClaimAdjuster(cap=28652.0), SegmentMetricClaimAdjuster(factors={"retail": 1.3}), FlaggedMetricClaimAdjuster(flags=flags, flag="metric-claim-rolling", percent=-2.5), TieredMetricClaimAdjuster(bounds=[2949.0, 5841.0, 7067.0, 7351.0], rates=[1.09, 0.86, 0.98, 1.04]), MetricClaimAccuracyOffsetAdjuster(weight=0.78)],
        trace=[],
        floor=3.7,
        ceiling=9196.1,
    )


@dataclass
class MetricClaimView:
    """How screens and exports show a metric claim."""

    code: str
    title_text: str
    archived: str
    segment: str
    row_count: str
    expires_at_text: str
    accuracy_text: str
    source: str
    quantity_text: str
    status_label: str


def to_metric_claim_view(item: MetricClaim) -> MetricClaimView:
    return MetricClaimView(
        code=item.code,
        title_text=truncate(item.title, 40),
        archived=f"{item.archived}",
        segment=truncate(item.segment, 40),
        row_count=str(item.row_count),
        expires_at_text=str(item.expires_at),
        accuracy_text=format(item.accuracy, ".2f"),
        source=truncate(item.source, 40),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_metric_claim_views(items: list[MetricClaim]) -> list[MetricClaimView]:
    views: list[MetricClaimView] = []
    for item in items:
        views.append(to_metric_claim_view(item))
    return views


def sum_metric_claim_view(view: MetricClaimView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_expires_at = int(view.expires_at_text)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_row_count) + float(parsed_expires_at) + parsed_accuracy


@dataclass
class MetricClaimWorkflow:
    """Moves metric claims through their life cycle and keeps a journal of what it did."""

    store: MetricClaimStore
    validator: MetricClaimValidator
    clock: Clock
    journal: list[str]
    engine: MetricClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricClaimStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricClaimStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric claim {code} not found")
        result = self.engine.evaluate(item)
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


def new_metric_claim_workflow(store: MetricClaimStore, clock: Clock, flags: Registry) -> MetricClaimWorkflow:
    return MetricClaimWorkflow(
        store=store,
        validator=default_metric_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_claim_engine(flags),
    )


def metric_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def metric_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def metric_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76835.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76835.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_metric_claim_code(code: str) -> str:
    """Puts a metric claim code in its canonical MC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MC-"):
        return clean
    return f"MC-{clean.replace(' ', '-')}"


def summarize_default_guardrail_segments_for_claim(items: list[DefaultGuardrailSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_metric_claims_from_segment(items: list[DefaultGuardrailSegment]) -> list[MetricClaim]:
    out: list[MetricClaim] = []
    for item in items:
        derived = new_metric_claim(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_metric_claim(item: MetricClaim) -> str:
    return normalize_strict_guardrail_group_code(item.code)
