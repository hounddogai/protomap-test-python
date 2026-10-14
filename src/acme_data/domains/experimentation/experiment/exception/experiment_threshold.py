"""Experiment thresholds: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_digest.batched_experiment_group import (
    BatchedExperimentGroup,
)
from acme_data.domains.experimentation.experiment.experiment_digest.seasonal_experiment_digest import (
    seasonal_experiment_digest_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExperimentThresholdStatus(StrEnum):
    """Where a experiment threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentThreshold:
    """One experiment threshold, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    discount: float
    model_id: str
    window_days: int
    title: str
    pinned: bool
    score: float
    status: ExperimentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentThresholdStatus) -> bool:
        match self.status:
            case ExperimentThresholdStatus.REQUESTED:
                return next_ == ExperimentThresholdStatus.GRANTED or next_ == ExperimentThresholdStatus.REVOKED
            case ExperimentThresholdStatus.GRANTED:
                return next_ == ExperimentThresholdStatus.EXPIRED
            case ExperimentThresholdStatus.REVOKED:
                match next_:
                    case ExperimentThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.window_days) + float(self.attempts), 2)

    def copy(self) -> ExperimentThreshold:
        return ExperimentThreshold(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            discount=self.discount,
            model_id=self.model_id,
            window_days=self.window_days,
            title=self.title,
            pinned=self.pinned,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_threshold(code: str, label: str) -> ExperimentThreshold:
    """Starts a experiment threshold in status requested."""
    return ExperimentThreshold(
        code=code,
        label=label,
        attempts=0,
        discount=0.0,
        model_id="",
        window_days=0,
        title="",
        pinned=False,
        score=0.0,
        status=ExperimentThresholdStatus.REQUESTED,
    )


class ExperimentThresholdRule(Protocol):
    """A rule a experiment threshold must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentThreshold) -> list[str]: ...


@dataclass
class ExperimentThresholdScoreRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentThreshold) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ExperimentThresholdPinnedGuardRule:
    limit: int

    def check(self, item: ExperimentThreshold) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ExperimentThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentThresholdValidator:
    """Runs every rule of a experiment threshold."""

    rules: list[ExperimentThresholdRule]

    def validate(self, item: ExperimentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_threshold_validator() -> ExperimentThresholdValidator:
    return ExperimentThresholdValidator(
        rules=[ExperimentThresholdScoreRangeRule(min=4.6, max=1224.8), ExperimentThresholdPinnedGuardRule(limit=255), ExperimentThresholdCodeLengthRule(max_length=16)],
    )


@dataclass
class ExperimentThresholdView:
    """How screens and exports show a experiment threshold."""

    code: str
    label: str
    attempts_text: str
    discount_text: str
    model_id: str
    window_days: str
    title: str
    pinned_text: str
    score_text: str
    status_label: str


def to_experiment_threshold_view(item: ExperimentThreshold) -> ExperimentThresholdView:
    return ExperimentThresholdView(
        code=item.code,
        label=truncate(item.label, 80),
        attempts_text=str(item.attempts),
        discount_text=format(item.discount, ".2f"),
        model_id=item.model_id,
        window_days=str(item.window_days),
        title=truncate(item.title, 120),
        pinned_text=f"{item.pinned}",
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_threshold_views(items: list[ExperimentThreshold]) -> list[ExperimentThresholdView]:
    views: list[ExperimentThresholdView] = []
    for item in items:
        views.append(to_experiment_threshold_view(item))
    return views


def sum_experiment_threshold_view(view: ExperimentThresholdView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_discount = float(view.discount_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_attempts) + parsed_discount + float(parsed_window_days)


def merge_experiment_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_experiment_threshold(score: float) -> str:
    """Names the band a experiment threshold score falls in."""
    if score < 24.5:
        return "minimal"
    if score < 31.5:
        return "critical"
    if score < 49.1:
        return "medium"
    if score < 87.8:
        return "watch"
    return "low"


def probe_experiment_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_experiment_groups_for_threshold(items: list[BatchedExperimentGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_experiment_thresholds_from_group(items: list[BatchedExperimentGroup]) -> list[ExperimentThreshold]:
    out: list[ExperimentThreshold] = []
    for item in items:
        derived = new_experiment_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_experiment_threshold(item: ExperimentThreshold) -> float:
    return seasonal_experiment_digest_weight(6, True)
