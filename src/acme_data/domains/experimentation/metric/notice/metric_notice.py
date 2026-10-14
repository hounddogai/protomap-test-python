"""Metric notices: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.budget.regional_exposure_proposal import (
    RegionalExposureProposal,
    classify_regional_exposure_proposal,
)
from acme_data.domains.experimentation.guardrail.batch.guardrail_batch import GuardrailBatch
from acme_data.domains.experimentation.guardrail.batch.guardrail_request import normalize_guardrail_request_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MetricNoticeStatus(StrEnum):
    """Where a metric notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MetricNotice:
    """One metric notice, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    segment: str
    archived: bool
    null_ratio: float
    discount: float
    status: MetricNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MetricNoticeStatus) -> bool:
        match self.status:
            case MetricNoticeStatus.PLANNED:
                return next_ == MetricNoticeStatus.SCHEDULED
            case MetricNoticeStatus.SCHEDULED:
                return next_ == MetricNoticeStatus.IN_PROGRESS
            case MetricNoticeStatus.IN_PROGRESS:
                return next_ == MetricNoticeStatus.CANCELLED
            case MetricNoticeStatus.COMPLETED:
                match next_:
                    case MetricNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(self.null_ratio * self.discount, 2)

    def copy(self) -> MetricNotice:
        return MetricNotice(
            code=self.code,
            name=self.name,
            visible=self.visible,
            segment=self.segment,
            archived=self.archived,
            null_ratio=self.null_ratio,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_metric_notice(code: str, name: str) -> MetricNotice:
    """Starts a metric notice in status planned."""
    return MetricNotice(
        code=code,
        name=name,
        visible=False,
        segment="",
        archived=False,
        null_ratio=0.0,
        discount=0.0,
        status=MetricNoticeStatus.PLANNED,
    )


class MetricNoticeRule(Protocol):
    """A rule a metric notice must pass. Check returns its problems, or none."""

    def check(self, item: MetricNotice) -> list[str]: ...


@dataclass
class MetricNoticeRequiredSegmentRule:
    message: str

    def check(self, item: MetricNotice) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricNoticeRequiredCodeRule:
    message: str

    def check(self, item: MetricNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricNoticeVisibleGuardRule:
    limit: float

    def check(self, item: MetricNotice) -> list[str]:
        if item.visible and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class MetricNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MetricNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class MetricNoticeNameLengthRule:
    max_length: int

    def check(self, item: MetricNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricNoticeCodeLengthRule:
    max_length: int

    def check(self, item: MetricNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricNoticeValidator:
    """Runs every rule of a metric notice."""

    rules: list[MetricNoticeRule]

    def validate(self, item: MetricNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_notice_validator() -> MetricNoticeValidator:
    return MetricNoticeValidator(
        rules=[MetricNoticeRequiredSegmentRule(message="metric notice needs an entry"), MetricNoticeRequiredCodeRule(message="metric notice needs a value"), MetricNoticeVisibleGuardRule(limit=3.0), MetricNoticeAllowedCodeRule(allowed=[]), MetricNoticeNameLengthRule(max_length=80), MetricNoticeCodeLengthRule(max_length=16)],
    )


class MetricNoticeStore(Protocol):
    """Keeps metric notices by code."""

    def find(self, code: str) -> MetricNotice | None: ...

    def save(self, item: MetricNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricNotice]: ...


@dataclass
class MemoryMetricNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricNotice]
    order: list[str]

    def find(self, code: str) -> MetricNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricNotice) -> None:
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

    def list(self) -> list[MetricNotice]:
        out: list[MetricNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_notice_store() -> MetricNoticeStore:
    return MemoryMetricNoticeStore(items={}, order=[])


@dataclass
class CachedMetricNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricNoticeStore
    entries: dict[str, MetricNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricNotice]:
        return self.inner.list()


def new_cached_metric_notice_store(inner: MemoryMetricNoticeStore, ttl: int, clock: Clock) -> MetricNoticeStore:
    return CachedMetricNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricNoticeQuery:
    """Selects metric notices. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricNotice]) -> list[MetricNotice]:
        matched: list[MetricNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_notices(store: MetricNoticeStore, query: MetricNoticeQuery) -> list[MetricNotice]:
    return query.apply(store.list())


class MetricNoticeStep(Protocol):
    """One step of the metric notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricNotice, value: float) -> float: ...


@dataclass
class FlaggedMetricNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentMetricNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: MetricNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricNoticeNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: MetricNotice, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumMetricNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMetricNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMetricNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MetricNoticeEngine:
    """Runs the metric notice steps in order and keeps a trace of each."""

    steps: list[MetricNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MetricNotice) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_metric_notice_engine(flags: Registry) -> MetricNoticeEngine:
    return MetricNoticeEngine(
        steps=[FlaggedMetricNoticeAdjuster(flags=flags, flag="metric-notice-global", percent=6.8), SegmentMetricNoticeAdjuster(factors={"online": 1.18, "central": 1.19}), MetricNoticeNullRatioOffsetAdjuster(weight=0.46), MinimumMetricNoticeAdjuster(minimum=49.7), TieredMetricNoticeAdjuster(bounds=[1436.0, 1688.0], rates=[1.02, 1.19]), RoundingMetricNoticeAdjuster(step=0.1)],
        trace=[],
        floor=0.4,
        ceiling=53332.1,
    )


@dataclass
class MetricNoticeView:
    """How screens and exports show a metric notice."""

    code: str
    name: str
    visible_text: str
    segment: str
    archived: str
    null_ratio: str
    discount: str
    status_label: str


def to_metric_notice_view(item: MetricNotice) -> MetricNoticeView:
    return MetricNoticeView(
        code=item.code,
        name=item.name,
        visible_text=f"{item.visible}",
        segment=item.segment,
        archived=f"{item.archived}",
        null_ratio=format(item.null_ratio, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_notice_views(items: list[MetricNotice]) -> list[MetricNoticeView]:
    views: list[MetricNoticeView] = []
    for item in items:
        views.append(to_metric_notice_view(item))
    return views


def sum_metric_notice_view(view: MetricNoticeView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_discount = float(view.discount)
    return parsed_null_ratio + parsed_discount


def merge_metric_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def metric_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_metric_notice(score: float) -> str:
    """Names the band a metric notice score falls in."""
    if score < 16.2:
        return "low"
    if score < 59.1:
        return "minimal"
    if score < 59.5:
        return "watch"
    if score < 89.9:
        return "high"
    return "critical"


def summarize_guardrail_batches_for_notice(items: list[GuardrailBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_metric_notices_from_batch(items: list[GuardrailBatch]) -> list[MetricNotice]:
    out: list[MetricNotice] = []
    for item in items:
        derived = new_metric_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_metric_notice(item: MetricNotice) -> str:
    return normalize_guardrail_request_code(item.code)


def summarize_regional_exposure_proposals_for_notice(items: list[RegionalExposureProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_metric_notices_from_proposal(items: list[RegionalExposureProposal]) -> list[MetricNotice]:
    out: list[MetricNotice] = []
    for item in items:
        derived = new_metric_notice(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_metric_notice(item: MetricNotice) -> str:
    return classify_regional_exposure_proposal(item.weighted_volume())
