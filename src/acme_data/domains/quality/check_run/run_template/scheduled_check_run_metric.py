"""Scheduled check run metrics: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.summary.incident_summary import IncidentSummary
from acme_data.domains.quality.incident.summary.legacy_incident_estimate import classify_legacy_incident_estimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ScheduledCheckRunMetricStatus(StrEnum):
    """Where a scheduled check run metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledCheckRunMetric:
    """One scheduled check run metric, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    created_at: int
    owner_id: str
    rate: float
    reviewer: str
    accuracy: float
    watermark: int
    model_id: str
    null_ratio: float
    status: ScheduledCheckRunMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCheckRunMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCheckRunMetricStatus) -> bool:
        match self.status:
            case ScheduledCheckRunMetricStatus.OPEN:
                return next_ == ScheduledCheckRunMetricStatus.IN_REVIEW or next_ == ScheduledCheckRunMetricStatus.RESOLVED
            case ScheduledCheckRunMetricStatus.IN_REVIEW:
                return next_ == ScheduledCheckRunMetricStatus.ARCHIVED
            case ScheduledCheckRunMetricStatus.RESOLVED:
                return next_ == ScheduledCheckRunMetricStatus.REOPENED
            case ScheduledCheckRunMetricStatus.REOPENED:
                match next_:
                    case ScheduledCheckRunMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCheckRunMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled check run metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled check run metric'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy - float(self.watermark), 2)

    def copy(self) -> ScheduledCheckRunMetric:
        return ScheduledCheckRunMetric(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            created_at=self.created_at,
            owner_id=self.owner_id,
            rate=self.rate,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            watermark=self.watermark,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_check_run_metric(code: str, name: str) -> ScheduledCheckRunMetric:
    """Starts a scheduled check run metric in status open."""
    return ScheduledCheckRunMetric(
        code=code,
        name=name,
        external_ref="",
        created_at=0,
        owner_id="",
        rate=0.0,
        reviewer="",
        accuracy=0.0,
        watermark=0,
        model_id="",
        null_ratio=0.0,
        status=ScheduledCheckRunMetricStatus.OPEN,
    )


class ScheduledCheckRunMetricRule(Protocol):
    """A rule a scheduled check run metric must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCheckRunMetric) -> list[str]: ...


@dataclass
class ScheduledCheckRunMetricAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: ScheduledCheckRunMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is not allowed"]
        return []


@dataclass
class ScheduledCheckRunMetricRequiredOwnerIdRule:
    message: str

    def check(self, item: ScheduledCheckRunMetric) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCheckRunMetricWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCheckRunMetric) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCheckRunMetricValidator:
    """Runs every rule of a scheduled check run metric."""

    rules: list[ScheduledCheckRunMetricRule]

    def validate(self, item: ScheduledCheckRunMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCheckRunMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCheckRunMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_check_run_metric_validator() -> ScheduledCheckRunMetricValidator:
    return ScheduledCheckRunMetricValidator(
        rules=[ScheduledCheckRunMetricAllowedModelIdRule(allowed=["rolling", "batched", "batched"]), ScheduledCheckRunMetricRequiredOwnerIdRule(message="scheduled check run metric needs this field"), ScheduledCheckRunMetricWatermarkRangeRule(min=16, max=255)],
    )


class ScheduledCheckRunMetricStore(Protocol):
    """Keeps scheduled check run metrics by code."""

    def find(self, code: str) -> ScheduledCheckRunMetric | None: ...

    def save(self, item: ScheduledCheckRunMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCheckRunMetric]: ...


@dataclass
class MemoryScheduledCheckRunMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCheckRunMetric]
    order: list[str]

    def find(self, code: str) -> ScheduledCheckRunMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCheckRunMetric) -> None:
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

    def list(self) -> list[ScheduledCheckRunMetric]:
        out: list[ScheduledCheckRunMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_check_run_metric_store() -> ScheduledCheckRunMetricStore:
    return MemoryScheduledCheckRunMetricStore(items={}, order=[])


@dataclass
class CachedScheduledCheckRunMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCheckRunMetricStore
    entries: dict[str, ScheduledCheckRunMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCheckRunMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCheckRunMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCheckRunMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCheckRunMetric]:
        return self.inner.list()


def new_cached_scheduled_check_run_metric_store(
    inner: MemoryScheduledCheckRunMetricStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCheckRunMetricStore:
    return CachedScheduledCheckRunMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCheckRunMetricQuery:
    """Selects scheduled check run metrics. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCheckRunMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCheckRunMetric]) -> list[ScheduledCheckRunMetric]:
        matched: list[ScheduledCheckRunMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_check_run_metrics(
    store: ScheduledCheckRunMetricStore,
    query: ScheduledCheckRunMetricQuery,
) -> list[ScheduledCheckRunMetric]:
    return query.apply(store.list())


@dataclass
class ScheduledCheckRunMetricView:
    """How screens and exports show a scheduled check run metric."""

    code: str
    name: str
    external_ref: str
    created_at: str
    owner_id: str
    rate_text: str
    reviewer: str
    accuracy_text: str
    watermark_text: str
    model_id_text: str
    null_ratio: str
    status_label: str


def to_scheduled_check_run_metric_view(item: ScheduledCheckRunMetric) -> ScheduledCheckRunMetricView:
    return ScheduledCheckRunMetricView(
        code=item.code,
        name=item.name,
        external_ref=item.external_ref,
        created_at=str(item.created_at),
        owner_id=truncate(item.owner_id, 80),
        rate_text=format(item.rate, ".2f"),
        reviewer=truncate(item.reviewer, 64),
        accuracy_text=format(item.accuracy, ".2f"),
        watermark_text=str(item.watermark),
        model_id_text=item.model_id,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_check_run_metric_views(items: list[ScheduledCheckRunMetric]) -> list[ScheduledCheckRunMetricView]:
    views: list[ScheduledCheckRunMetricView] = []
    for item in items:
        views.append(to_scheduled_check_run_metric_view(item))
    return views


def sum_scheduled_check_run_metric_view(view: ScheduledCheckRunMetricView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_rate = float(view.rate_text)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_created_at) + parsed_rate + parsed_accuracy


def normalize_scheduled_check_run_metric_code(code: str) -> str:
    """Puts a scheduled check run metric code in its canonical SCRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRM-"):
        return clean
    return f"SCRM-{clean.replace(' ', '-')}"


def classify_scheduled_check_run_metric(score: float) -> str:
    """Names the band a scheduled check run metric score falls in."""
    if score < 40.7:
        return "ok"
    if score < 92.5:
        return "high"
    return "critical"


def summarize_incident_summaries_for_metric(items: list[IncidentSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_check_run_metrics_from_summary(items: list[IncidentSummary]) -> list[ScheduledCheckRunMetric]:
    out: list[ScheduledCheckRunMetric] = []
    for item in items:
        derived = new_scheduled_check_run_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_scheduled_check_run_metric(item: ScheduledCheckRunMetric) -> str:
    return classify_legacy_incident_estimate(item.adjusted_exposure())
