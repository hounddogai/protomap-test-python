"""Quarantine metrics: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.ledger.capped_check_run_review import classify_capped_check_run_review
from acme_data.domains.quality.check_run.ledger.check_run_ledger import CheckRunLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class QuarantineMetricStatus(StrEnum):
    """Where a quarantine metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineMetric:
    """The record of a quarantine metric and its current status."""

    code: str
    title: str
    summary: str
    accuracy: float
    watermark: int
    maximum: float
    retries: int
    null_ratio: float
    sequence: int
    status: QuarantineMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineMetricStatus) -> bool:
        match self.status:
            case QuarantineMetricStatus.OPEN:
                return next_ == QuarantineMetricStatus.RESOLVED
            case QuarantineMetricStatus.IN_REVIEW:
                return next_ == QuarantineMetricStatus.RESOLVED
            case QuarantineMetricStatus.RESOLVED:
                match next_:
                    case QuarantineMetricStatus.REOPENED:
                        return True
                return False
            case QuarantineMetricStatus.REOPENED:
                return next_ == QuarantineMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: QuarantineMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.maximum * float(self.watermark), 2)

    def copy(self) -> QuarantineMetric:
        return QuarantineMetric(
            code=self.code,
            title=self.title,
            summary=self.summary,
            accuracy=self.accuracy,
            watermark=self.watermark,
            maximum=self.maximum,
            retries=self.retries,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_metric(code: str, title: str) -> QuarantineMetric:
    """Starts a quarantine metric in status open."""
    return QuarantineMetric(
        code=code,
        title=title,
        summary="",
        accuracy=0.0,
        watermark=0,
        maximum=0.0,
        retries=0,
        null_ratio=0.0,
        sequence=0,
        status=QuarantineMetricStatus.OPEN,
    )


class QuarantineMetricRule(Protocol):
    """A rule a quarantine metric must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineMetric) -> list[str]: ...


@dataclass
class QuarantineMetricSummaryLengthRule:
    max_length: int

    def check(self, item: QuarantineMetric) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineMetricRequiredTitleRule:
    message: str

    def check(self, item: QuarantineMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineMetricWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineMetric) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineMetricAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineMetric) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineMetricAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QuarantineMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class QuarantineMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineMetric) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineMetricValidator:
    """Runs every rule of a quarantine metric."""

    rules: list[QuarantineMetricRule]

    def validate(self, item: QuarantineMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_metric_validator() -> QuarantineMetricValidator:
    return QuarantineMetricValidator(
        rules=[QuarantineMetricSummaryLengthRule(max_length=86400), QuarantineMetricRequiredTitleRule(message="quarantine metric needs a value"), QuarantineMetricWatermarkRangeRule(min=64, max=1000), QuarantineMetricAccuracyRangeRule(min=9.1, max=83.8), QuarantineMetricAllowedTitleRule(allowed=["strict"]), QuarantineMetricMaximumRangeRule(min=2.4, max=893.8)],
    )


class QuarantineMetricStore(Protocol):
    """Keeps quarantine metrics by code."""

    def find(self, code: str) -> QuarantineMetric | None: ...

    def save(self, item: QuarantineMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineMetric]: ...


@dataclass
class MemoryQuarantineMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineMetric]
    order: list[str]

    def find(self, code: str) -> QuarantineMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineMetric) -> None:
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

    def list(self) -> list[QuarantineMetric]:
        out: list[QuarantineMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_metric_store() -> QuarantineMetricStore:
    return MemoryQuarantineMetricStore(items={}, order=[])


@dataclass
class CachedQuarantineMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineMetricStore
    entries: dict[str, QuarantineMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineMetric]:
        return self.inner.list()


def new_cached_quarantine_metric_store(
    inner: MemoryQuarantineMetricStore,
    ttl: int,
    clock: Clock,
) -> QuarantineMetricStore:
    return CachedQuarantineMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineMetricQuery:
    """Selects quarantine metrics. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineMetric]) -> list[QuarantineMetric]:
        matched: list[QuarantineMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_metrics(store: QuarantineMetricStore, query: QuarantineMetricQuery) -> list[QuarantineMetric]:
    return query.apply(store.list())


class QuarantineMetricModifier(Protocol):
    """One step of the quarantine metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineMetric, value: float) -> float: ...


@dataclass
class CapQuarantineMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QuarantineMetricNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: QuarantineMetric, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedQuarantineMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQuarantineMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleQuarantineMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QuarantineMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QuarantineMetricEngine:
    """Runs the quarantine metric steps in order and keeps a trace of each."""

    steps: list[QuarantineMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QuarantineMetric) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[QuarantineMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_quarantine_metric_engine(flags: Registry) -> QuarantineMetricEngine:
    return QuarantineMetricEngine(
        steps=[CapQuarantineMetricAdjuster(cap=46113.0), QuarantineMetricNullRatioOffsetAdjuster(weight=1.53), FlaggedQuarantineMetricAdjuster(flags=flags, flag="quarantine-metric-strict", percent=-0.9), TieredQuarantineMetricAdjuster(bounds=[3875.0, 6079.0], rates=[0.95, 0.97]), TitleQuarantineMetricAdjuster(factors={"west": 1.04, "online": 0.76, "retail": 1.11})],
        trace=[],
        floor=4.5,
        ceiling=57759.2,
    )


@dataclass
class QuarantineMetricView:
    """How screens and exports show a quarantine metric."""

    code_text: str
    title: str
    summary: str
    accuracy_text: str
    watermark_text: str
    maximum: str
    retries: str
    null_ratio: str
    sequence: str
    status_label: str


def to_quarantine_metric_view(item: QuarantineMetric) -> QuarantineMetricView:
    return QuarantineMetricView(
        code_text=item.code,
        title=item.title,
        summary=item.summary,
        accuracy_text=format(item.accuracy, ".2f"),
        watermark_text=str(item.watermark),
        maximum=format(item.maximum, ".2f"),
        retries=str(item.retries),
        null_ratio=format(item.null_ratio, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_metric_views(items: list[QuarantineMetric]) -> list[QuarantineMetricView]:
    views: list[QuarantineMetricView] = []
    for item in items:
        views.append(to_quarantine_metric_view(item))
    return views


def sum_quarantine_metric_view(view: QuarantineMetricView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_watermark = int(view.watermark_text)
    parsed_maximum = float(view.maximum)
    return parsed_accuracy + float(parsed_watermark) + parsed_maximum


def normalize_quarantine_metric_code(code: str) -> str:
    """Puts a quarantine metric code in its canonical QM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QM-"):
        return clean
    return f"QM-{clean.replace(' ', '-')}"


def merge_quarantine_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def quarantine_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32697.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32697.0:
            break
        spent += amount
        accepted += 1
    return accepted


def quarantine_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_check_run_ledgers_for_metric(items: list[CheckRunLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_quarantine_metrics_from_ledger(items: list[CheckRunLedger]) -> list[QuarantineMetric]:
    out: list[QuarantineMetric] = []
    for item in items:
        derived = new_quarantine_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_quarantine_metric(item: QuarantineMetric) -> str:
    return classify_capped_check_run_review(item.adjusted_exposure())
