"""Metric bundles: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.policy.exposure_baseline import ExposureBaseline
from acme_data.domains.experimentation.exposure.policy.fallback_exposure_snapshot import (
    normalize_fallback_exposure_snapshot_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MetricBundleStatus(StrEnum):
    """Where a metric bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MetricBundle:
    """A metric bundle as the metric team keeps it."""

    code: str
    name: str
    revision: int
    title: str
    version: int
    model_id: str
    score: float
    attempts: int
    grace_days: int
    batch_size: int
    ends_at: int
    status: MetricBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MetricBundleStatus) -> bool:
        match self.status:
            case MetricBundleStatus.PLANNED:
                return next_ == MetricBundleStatus.COMPLETED or next_ == MetricBundleStatus.CANCELLED
            case MetricBundleStatus.SCHEDULED:
                match next_:
                    case MetricBundleStatus.CANCELLED:
                        return True
                return False
            case MetricBundleStatus.IN_PROGRESS:
                return next_ == MetricBundleStatus.COMPLETED
            case MetricBundleStatus.COMPLETED:
                return next_ == MetricBundleStatus.CANCELLED
        return False

    def move_to(self, next_: MetricBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'metric bundle'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.batch_size) * self.score, 2)

    def copy(self) -> MetricBundle:
        return MetricBundle(
            code=self.code,
            name=self.name,
            revision=self.revision,
            title=self.title,
            version=self.version,
            model_id=self.model_id,
            score=self.score,
            attempts=self.attempts,
            grace_days=self.grace_days,
            batch_size=self.batch_size,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_bundle(code: str, name: str) -> MetricBundle:
    """Starts a metric bundle in status planned."""
    return MetricBundle(
        code=code,
        name=name,
        revision=0,
        title="",
        version=0,
        model_id="",
        score=0.0,
        attempts=0,
        grace_days=0,
        batch_size=0,
        ends_at=0,
        status=MetricBundleStatus.PLANNED,
    )


class MetricBundleRule(Protocol):
    """A rule a metric bundle must pass. Check returns its problems, or none."""

    def check(self, item: MetricBundle) -> list[str]: ...


@dataclass
class MetricBundleRequiredModelIdRule:
    message: str

    def check(self, item: MetricBundle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricBundleRequiredTitleRule:
    message: str

    def check(self, item: MetricBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricBundleCodeLengthRule:
    max_length: int

    def check(self, item: MetricBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricBundleValidator:
    """Runs every rule of a metric bundle."""

    rules: list[MetricBundleRule]

    def validate(self, item: MetricBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_bundle_validator() -> MetricBundleValidator:
    return MetricBundleValidator(
        rules=[MetricBundleRequiredModelIdRule(message="metric bundle needs an entry"), MetricBundleRequiredTitleRule(message="metric bundle needs an entry"), MetricBundleCodeLengthRule(max_length=86400)],
    )


def probe_metric_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_metric_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_exposure_baselines_for_bundle(items: list[ExposureBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_metric_bundles_from_baseline(items: list[ExposureBaseline]) -> list[MetricBundle]:
    out: list[MetricBundle] = []
    for item in items:
        derived = new_metric_bundle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_metric_bundle(item: MetricBundle) -> str:
    return normalize_fallback_exposure_snapshot_code(item.code)
