"""Lenient analysis metrics: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.budget.adaptive_exposure_budget import (
    adaptive_exposure_budget_bucket,
)
from acme_data.domains.experimentation.exposure.budget.regional_exposure_proposal import RegionalExposureProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class LenientAnalysisMetricStatus(StrEnum):
    """Where a lenient analysis metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientAnalysisMetric:
    """A lenient analysis metric. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    external_ref: str
    discount: float
    drift: float
    window_days: int
    sample_rate: float
    floor_value: float
    label: str
    maximum: float
    status: LenientAnalysisMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAnalysisMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientAnalysisMetricStatus) -> bool:
        match self.status:
            case LenientAnalysisMetricStatus.REQUESTED:
                return next_ == LenientAnalysisMetricStatus.REVOKED
            case LenientAnalysisMetricStatus.GRANTED:
                match next_:
                    case LenientAnalysisMetricStatus.REVOKED | LenientAnalysisMetricStatus.EXPIRED:
                        return True
                return False
            case LenientAnalysisMetricStatus.REVOKED:
                match next_:
                    case LenientAnalysisMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAnalysisMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient analysis metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(self.maximum * self.sample_rate, 2)

    def copy(self) -> LenientAnalysisMetric:
        return LenientAnalysisMetric(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            external_ref=self.external_ref,
            discount=self.discount,
            drift=self.drift,
            window_days=self.window_days,
            sample_rate=self.sample_rate,
            floor_value=self.floor_value,
            label=self.label,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_analysis_metric(code: str, name: str) -> LenientAnalysisMetric:
    """Starts a lenient analysis metric in status requested."""
    return LenientAnalysisMetric(
        code=code,
        name=name,
        dataset_id="",
        external_ref="",
        discount=0.0,
        drift=0.0,
        window_days=0,
        sample_rate=0.0,
        floor_value=0.0,
        label="",
        maximum=0.0,
        status=LenientAnalysisMetricStatus.REQUESTED,
    )


class LenientAnalysisMetricRule(Protocol):
    """A rule a lenient analysis metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientAnalysisMetric) -> list[str]: ...


@dataclass
class LenientAnalysisMetricExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisMetric) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisMetricDatasetIdLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisMetric) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisMetricDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientAnalysisMetric) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LenientAnalysisMetricWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientAnalysisMetric) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAnalysisMetricValidator:
    """Runs every rule of a lenient analysis metric."""

    rules: list[LenientAnalysisMetricRule]

    def validate(self, item: LenientAnalysisMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientAnalysisMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAnalysisMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_analysis_metric_validator() -> LenientAnalysisMetricValidator:
    return LenientAnalysisMetricValidator(
        rules=[LenientAnalysisMetricExternalRefLengthRule(max_length=86400), LenientAnalysisMetricDatasetIdLengthRule(max_length=1000), LenientAnalysisMetricDriftRangeRule(min=1.9, max=1089.4), LenientAnalysisMetricWindowDaysRangeRule(min=80, max=255)],
    )


class LenientAnalysisMetricStore(Protocol):
    """Keeps lenient analysis metrics by code."""

    def find(self, code: str) -> LenientAnalysisMetric | None: ...

    def save(self, item: LenientAnalysisMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAnalysisMetric]: ...


@dataclass
class MemoryLenientAnalysisMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAnalysisMetric]
    order: list[str]

    def find(self, code: str) -> LenientAnalysisMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAnalysisMetric) -> None:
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

    def list(self) -> list[LenientAnalysisMetric]:
        out: list[LenientAnalysisMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_analysis_metric_store() -> LenientAnalysisMetricStore:
    return MemoryLenientAnalysisMetricStore(items={}, order=[])


@dataclass
class CachedLenientAnalysisMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAnalysisMetricStore
    entries: dict[str, LenientAnalysisMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAnalysisMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAnalysisMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAnalysisMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAnalysisMetric]:
        return self.inner.list()


def new_cached_lenient_analysis_metric_store(
    inner: MemoryLenientAnalysisMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientAnalysisMetricStore:
    return CachedLenientAnalysisMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAnalysisMetricQuery:
    """Selects lenient analysis metrics. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAnalysisMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAnalysisMetric]) -> list[LenientAnalysisMetric]:
        matched: list[LenientAnalysisMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_analysis_metrics(
    store: LenientAnalysisMetricStore,
    query: LenientAnalysisMetricQuery,
) -> list[LenientAnalysisMetric]:
    return query.apply(store.list())


@dataclass
class LenientAnalysisMetricView:
    """How screens and exports show a lenient analysis metric."""

    code: str
    name_text: str
    dataset_id_text: str
    external_ref: str
    discount_text: str
    drift: str
    window_days_text: str
    sample_rate_text: str
    floor_value_text: str
    label: str
    maximum: str
    status_label: str


def to_lenient_analysis_metric_view(item: LenientAnalysisMetric) -> LenientAnalysisMetricView:
    return LenientAnalysisMetricView(
        code=item.code,
        name_text=truncate(item.name, 40),
        dataset_id_text=item.dataset_id,
        external_ref=item.external_ref,
        discount_text=format(item.discount, ".2f"),
        drift=format(item.drift, ".2f"),
        window_days_text=str(item.window_days),
        sample_rate_text=format(item.sample_rate, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_analysis_metric_views(items: list[LenientAnalysisMetric]) -> list[LenientAnalysisMetricView]:
    views: list[LenientAnalysisMetricView] = []
    for item in items:
        views.append(to_lenient_analysis_metric_view(item))
    return views


def sum_lenient_analysis_metric_view(view: LenientAnalysisMetricView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_drift = float(view.drift)
    parsed_window_days = int(view.window_days_text)
    return parsed_discount + parsed_drift + float(parsed_window_days)


def merge_lenient_analysis_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_analysis_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_lenient_analysis_metric(score: float) -> str:
    """Names the band a lenient analysis metric score falls in."""
    if score < 35.4:
        return "watch"
    if score < 88.8:
        return "minimal"
    return "elevated"


def summarize_regional_exposure_proposals_for_metric(items: list[RegionalExposureProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_lenient_analysis_metrics_from_proposal(
    items: list[RegionalExposureProposal],
) -> list[LenientAnalysisMetric]:
    out: list[LenientAnalysisMetric] = []
    for item in items:
        derived = new_lenient_analysis_metric(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_lenient_analysis_metric(item: LenientAnalysisMetric) -> str:
    return adaptive_exposure_budget_bucket(item.projected_load())
