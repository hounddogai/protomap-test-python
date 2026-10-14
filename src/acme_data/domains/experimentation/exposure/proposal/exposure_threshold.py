"""Exposure thresholds: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.fallback_variant_manifest.fallback_variant_exception import (
    FallbackVariantException,
    classify_fallback_variant_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureThresholdStatus(StrEnum):
    """Where a exposure threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureThreshold:
    """One exposure threshold, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    contact_email: str
    sample_rate: float
    status: ExposureThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureThresholdStatus) -> bool:
        match self.status:
            case ExposureThresholdStatus.NEW:
                match next_:
                    case ExposureThresholdStatus.DONE | ExposureThresholdStatus.FAILED:
                        return True
                return False
            case ExposureThresholdStatus.QUEUED:
                match next_:
                    case ExposureThresholdStatus.RUNNING:
                        return True
                return False
            case ExposureThresholdStatus.RUNNING:
                match next_:
                    case ExposureThresholdStatus.DONE:
                        return True
                return False
            case ExposureThresholdStatus.DONE:
                match next_:
                    case ExposureThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> ExposureThreshold:
        return ExposureThreshold(
            code=self.code,
            name=self.name,
            segment=self.segment,
            contact_email=self.contact_email,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_exposure_threshold(code: str, name: str) -> ExposureThreshold:
    """Starts a exposure threshold in status new."""
    return ExposureThreshold(
        code=code,
        name=name,
        segment="",
        contact_email="",
        sample_rate=0.0,
        status=ExposureThresholdStatus.NEW,
    )


class ExposureThresholdRule(Protocol):
    """A rule a exposure threshold must pass. Check returns its problems, or none."""

    def check(self, item: ExposureThreshold) -> list[str]: ...


@dataclass
class ExposureThresholdSegmentLengthRule:
    max_length: int

    def check(self, item: ExposureThreshold) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureThresholdRequiredSegmentRule:
    message: str

    def check(self, item: ExposureThreshold) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureThresholdRequiredContactEmailRule:
    message: str

    def check(self, item: ExposureThreshold) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ExposureThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureThresholdRequiredCodeRule:
    message: str

    def check(self, item: ExposureThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureThresholdValidator:
    """Runs every rule of a exposure threshold."""

    rules: list[ExposureThresholdRule]

    def validate(self, item: ExposureThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_threshold_validator() -> ExposureThresholdValidator:
    return ExposureThresholdValidator(
        rules=[ExposureThresholdSegmentLengthRule(max_length=64), ExposureThresholdRequiredSegmentRule(message="exposure threshold needs this field"), ExposureThresholdRequiredContactEmailRule(message="exposure threshold needs this field"), ExposureThresholdCodeLengthRule(max_length=32), ExposureThresholdRequiredCodeRule(message="exposure threshold needs an entry")],
    )


class ExposureThresholdStore(Protocol):
    """Keeps exposure thresholds by code."""

    def find(self, code: str) -> ExposureThreshold | None: ...

    def save(self, item: ExposureThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureThreshold]: ...


@dataclass
class MemoryExposureThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureThreshold]
    order: list[str]

    def find(self, code: str) -> ExposureThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureThreshold) -> None:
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

    def list(self) -> list[ExposureThreshold]:
        out: list[ExposureThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_threshold_store() -> ExposureThresholdStore:
    return MemoryExposureThresholdStore(items={}, order=[])


@dataclass
class CachedExposureThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureThresholdStore
    entries: dict[str, ExposureThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureThreshold]:
        return self.inner.list()


def new_cached_exposure_threshold_store(
    inner: MemoryExposureThresholdStore,
    ttl: int,
    clock: Clock,
) -> ExposureThresholdStore:
    return CachedExposureThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureThresholdQuery:
    """Selects exposure thresholds. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureThreshold]) -> list[ExposureThreshold]:
        matched: list[ExposureThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_thresholds(
    store: ExposureThresholdStore,
    query: ExposureThresholdQuery,
) -> list[ExposureThreshold]:
    return query.apply(store.list())


class ExposureThresholdFactor(Protocol):
    """One step of the exposure threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureThreshold, value: float) -> float: ...


@dataclass
class RoundingExposureThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExposureThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentExposureThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ExposureThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExposureThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExposureThresholdEngine:
    """Runs the exposure threshold steps in order and keeps a trace of each."""

    steps: list[ExposureThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposureThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_threshold_engine() -> ExposureThresholdEngine:
    return ExposureThresholdEngine(
        steps=[RoundingExposureThresholdAdjuster(step=0.05), TieredExposureThresholdAdjuster(bounds=[1682.0, 2699.0, 3430.0, 8746.0], rates=[1.09, 0.98, 1.16, 1.16]), SegmentExposureThresholdAdjuster(factors={"online": 1.28, "north": 1.27, "east": 0.88}), PercentExposureThresholdAdjuster(percent=-11.7)],
        trace=[],
        floor=3.7,
        ceiling=62567.3,
    )


@dataclass
class ExposureThresholdView:
    """How screens and exports show a exposure threshold."""

    code: str
    name: str
    segment: str
    contact_email_text: str
    sample_rate: str
    status_label: str


def to_exposure_threshold_view(item: ExposureThreshold) -> ExposureThresholdView:
    return ExposureThresholdView(
        code=truncate(item.code, 80),
        name=item.name,
        segment=truncate(item.segment, 120),
        contact_email_text=truncate(item.contact_email, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_threshold_views(items: list[ExposureThreshold]) -> list[ExposureThresholdView]:
    views: list[ExposureThresholdView] = []
    for item in items:
        views.append(to_exposure_threshold_view(item))
    return views


def sum_exposure_threshold_view(view: ExposureThresholdView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


@dataclass
class ExposureThresholdReport:
    """Totals of exposure thresholds by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_exposure_threshold_report(
    title: str,
    items: list[ExposureThreshold],
    clock: Clock,
) -> ExposureThresholdReport:
    groups: dict[str, list[ExposureThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ExposureThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_exposure_threshold(score: float) -> str:
    """Names the band a exposure threshold score falls in."""
    if score < 52.5:
        return "high"
    if score < 52.9:
        return "medium"
    if score < 59.5:
        return "ok"
    if score < 89.1:
        return "watch"
    return "elevated"


def normalize_exposure_threshold_code(code: str) -> str:
    """Puts a exposure threshold code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"


def probe_exposure_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_variant_exceptions_for_threshold(items: list[FallbackVariantException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_exposure_thresholds_from_exception(items: list[FallbackVariantException]) -> list[ExposureThreshold]:
    out: list[ExposureThreshold] = []
    for item in items:
        derived = new_exposure_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_exposure_threshold(item: ExposureThreshold) -> str:
    return classify_fallback_variant_exception(item.measured_value())
