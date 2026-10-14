"""Legacy query plan metrics: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.segment.cache_entry_audit import CacheEntryAudit
from acme_data.domains.semantic.cache_entry.segment.manual_cache_entry_segment import (
    normalize_manual_cache_entry_segment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyQueryPlanMetricStatus(StrEnum):
    """Where a legacy query plan metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyQueryPlanMetric:
    """The record of a legacy query plan metric and its current status."""

    code: str
    label: str
    active: bool
    ratio: float
    summary: str
    status: LegacyQueryPlanMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryPlanMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryPlanMetricStatus) -> bool:
        match self.status:
            case LegacyQueryPlanMetricStatus.REQUESTED:
                match next_:
                    case LegacyQueryPlanMetricStatus.GRANTED:
                        return True
                return False
            case LegacyQueryPlanMetricStatus.GRANTED:
                return next_ == LegacyQueryPlanMetricStatus.REVOKED or next_ == LegacyQueryPlanMetricStatus.EXPIRED
            case LegacyQueryPlanMetricStatus.REVOKED:
                return next_ == LegacyQueryPlanMetricStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyQueryPlanMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query plan metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> LegacyQueryPlanMetric:
        return LegacyQueryPlanMetric(
            code=self.code,
            label=self.label,
            active=self.active,
            ratio=self.ratio,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_query_plan_metric(code: str, label: str) -> LegacyQueryPlanMetric:
    """Starts a legacy query plan metric in status requested."""
    return LegacyQueryPlanMetric(
        code=code,
        label=label,
        active=False,
        ratio=0.0,
        summary="",
        status=LegacyQueryPlanMetricStatus.REQUESTED,
    )


class LegacyQueryPlanMetricRule(Protocol):
    """A rule a legacy query plan metric must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryPlanMetric) -> list[str]: ...


@dataclass
class LegacyQueryPlanMetricActiveGuardRule:
    limit: float

    def check(self, item: LegacyQueryPlanMetric) -> list[str]:
        if item.active and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while active"]
        return []


@dataclass
class LegacyQueryPlanMetricRequiredCodeRule:
    message: str

    def check(self, item: LegacyQueryPlanMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryPlanMetricCodePrefixRule:
    prefix: str

    def check(self, item: LegacyQueryPlanMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyQueryPlanMetricAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyQueryPlanMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class LegacyQueryPlanMetricValidator:
    """Runs every rule of a legacy query plan metric."""

    rules: list[LegacyQueryPlanMetricRule]

    def validate(self, item: LegacyQueryPlanMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyQueryPlanMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryPlanMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_plan_metric_validator() -> LegacyQueryPlanMetricValidator:
    return LegacyQueryPlanMetricValidator(
        rules=[LegacyQueryPlanMetricActiveGuardRule(limit=8.1), LegacyQueryPlanMetricRequiredCodeRule(message="legacy query plan metric needs this field"), LegacyQueryPlanMetricCodePrefixRule(prefix="OPS"), LegacyQueryPlanMetricAllowedLabelRule(allowed=[])],
    )


class LegacyQueryPlanMetricStore(Protocol):
    """Keeps legacy query plan metrics by code."""

    def find(self, code: str) -> LegacyQueryPlanMetric | None: ...

    def save(self, item: LegacyQueryPlanMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryPlanMetric]: ...


@dataclass
class MemoryLegacyQueryPlanMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryPlanMetric]
    order: list[str]

    def find(self, code: str) -> LegacyQueryPlanMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryPlanMetric) -> None:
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

    def list(self) -> list[LegacyQueryPlanMetric]:
        out: list[LegacyQueryPlanMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_plan_metric_store() -> LegacyQueryPlanMetricStore:
    return MemoryLegacyQueryPlanMetricStore(items={}, order=[])


@dataclass
class CachedLegacyQueryPlanMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryPlanMetricStore
    entries: dict[str, LegacyQueryPlanMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryPlanMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryPlanMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryPlanMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryPlanMetric]:
        return self.inner.list()


def new_cached_legacy_query_plan_metric_store(
    inner: MemoryLegacyQueryPlanMetricStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryPlanMetricStore:
    return CachedLegacyQueryPlanMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryPlanMetricQuery:
    """Selects legacy query plan metrics. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryPlanMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryPlanMetric]) -> list[LegacyQueryPlanMetric]:
        matched: list[LegacyQueryPlanMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_plan_metrics(
    store: LegacyQueryPlanMetricStore,
    query: LegacyQueryPlanMetricQuery,
) -> list[LegacyQueryPlanMetric]:
    return query.apply(store.list())


class LegacyQueryPlanMetricStep(Protocol):
    """One step of the legacy query plan metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQueryPlanMetric, value: float) -> float: ...


@dataclass
class RoundingLegacyQueryPlanMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyQueryPlanMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyQueryPlanMetricRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: LegacyQueryPlanMetric, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LabelLegacyQueryPlanMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyQueryPlanMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyQueryPlanMetricEngine:
    """Runs the legacy query plan metric steps in order and keeps a trace of each."""

    steps: list[LegacyQueryPlanMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyQueryPlanMetric) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyQueryPlanMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_query_plan_metric_engine() -> LegacyQueryPlanMetricEngine:
    return LegacyQueryPlanMetricEngine(
        steps=[RoundingLegacyQueryPlanMetricAdjuster(step=0.05), LegacyQueryPlanMetricRatioOffsetAdjuster(weight=0.65), LabelLegacyQueryPlanMetricAdjuster(factors={"south": 1.08})],
        trace=[],
        floor=3.6,
        ceiling=36078.5,
    )


@dataclass
class LegacyQueryPlanMetricView:
    """How screens and exports show a legacy query plan metric."""

    code: str
    label_text: str
    active: str
    ratio: str
    summary_text: str
    status_label: str


def to_legacy_query_plan_metric_view(item: LegacyQueryPlanMetric) -> LegacyQueryPlanMetricView:
    return LegacyQueryPlanMetricView(
        code=item.code,
        label_text=item.label,
        active=f"{item.active}",
        ratio=format(item.ratio, ".2f"),
        summary_text=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_plan_metric_views(items: list[LegacyQueryPlanMetric]) -> list[LegacyQueryPlanMetricView]:
    views: list[LegacyQueryPlanMetricView] = []
    for item in items:
        views.append(to_legacy_query_plan_metric_view(item))
    return views


def sum_legacy_query_plan_metric_view(view: LegacyQueryPlanMetricView) -> float:
    parsed_ratio = float(view.ratio)
    return parsed_ratio


def legacy_query_plan_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def legacy_query_plan_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_query_plan_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30657.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30657.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_query_plan_metric_code(code: str) -> str:
    """Puts a legacy query plan metric code in its canonical LQPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQPM-"):
        return clean
    return f"LQPM-{clean.replace(' ', '-')}"


def summarize_cache_entry_audits_for_metric(items: list[CacheEntryAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_query_plan_metrics_from_audit(items: list[CacheEntryAudit]) -> list[LegacyQueryPlanMetric]:
    out: list[LegacyQueryPlanMetric] = []
    for item in items:
        derived = new_legacy_query_plan_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_legacy_query_plan_metric(item: LegacyQueryPlanMetric) -> str:
    return normalize_manual_cache_entry_segment_code(item.code)
