"""Adaptive cell run estimates: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveCellRunEstimateStatus(StrEnum):
    """Where a adaptive cell run estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveCellRunEstimate:
    """A adaptive cell run estimate as the cell run team keeps it."""

    code: str
    name: str
    model_id: str
    country: str
    grace_days: int
    status: AdaptiveCellRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCellRunEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCellRunEstimateStatus) -> bool:
        match self.status:
            case AdaptiveCellRunEstimateStatus.IDLE:
                return next_ == AdaptiveCellRunEstimateStatus.WARMING or next_ == AdaptiveCellRunEstimateStatus.READY
            case AdaptiveCellRunEstimateStatus.WARMING:
                return next_ == AdaptiveCellRunEstimateStatus.READY
            case AdaptiveCellRunEstimateStatus.READY:
                return next_ == AdaptiveCellRunEstimateStatus.DRAINING or next_ == AdaptiveCellRunEstimateStatus.STOPPED
            case AdaptiveCellRunEstimateStatus.DRAINING:
                return next_ == AdaptiveCellRunEstimateStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveCellRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cell run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> AdaptiveCellRunEstimate:
        return AdaptiveCellRunEstimate(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            country=self.country,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_cell_run_estimate(code: str, name: str) -> AdaptiveCellRunEstimate:
    """Starts a adaptive cell run estimate in status idle."""
    return AdaptiveCellRunEstimate(
        code=code,
        name=name,
        model_id="",
        country="",
        grace_days=0,
        status=AdaptiveCellRunEstimateStatus.IDLE,
    )


class AdaptiveCellRunEstimateRule(Protocol):
    """A rule a adaptive cell run estimate must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCellRunEstimate) -> list[str]: ...


@dataclass
class AdaptiveCellRunEstimateNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveCellRunEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCellRunEstimateCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveCellRunEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCellRunEstimateModelIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveCellRunEstimate) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCellRunEstimateRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCellRunEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCellRunEstimateCountryLengthRule:
    max_length: int

    def check(self, item: AdaptiveCellRunEstimate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCellRunEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveCellRunEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class AdaptiveCellRunEstimateValidator:
    """Runs every rule of a adaptive cell run estimate."""

    rules: list[AdaptiveCellRunEstimateRule]

    def validate(self, item: AdaptiveCellRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCellRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCellRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cell_run_estimate_validator() -> AdaptiveCellRunEstimateValidator:
    return AdaptiveCellRunEstimateValidator(
        rules=[AdaptiveCellRunEstimateNameLengthRule(max_length=3600), AdaptiveCellRunEstimateCodeLengthRule(max_length=80), AdaptiveCellRunEstimateModelIdLengthRule(max_length=16), AdaptiveCellRunEstimateRequiredCodeRule(message="adaptive cell run estimate needs an entry"), AdaptiveCellRunEstimateCountryLengthRule(max_length=80), AdaptiveCellRunEstimateAllowedCodeRule(allowed=["tiered", "manual"])],
    )


@dataclass
class AdaptiveCellRunEstimateView:
    """How screens and exports show a adaptive cell run estimate."""

    code_text: str
    name: str
    model_id_text: str
    country: str
    grace_days: str
    status_label: str


def to_adaptive_cell_run_estimate_view(item: AdaptiveCellRunEstimate) -> AdaptiveCellRunEstimateView:
    return AdaptiveCellRunEstimateView(
        code_text=item.code,
        name=item.name,
        model_id_text=item.model_id,
        country=item.country,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_cell_run_estimate_views(items: list[AdaptiveCellRunEstimate]) -> list[AdaptiveCellRunEstimateView]:
    views: list[AdaptiveCellRunEstimateView] = []
    for item in items:
        views.append(to_adaptive_cell_run_estimate_view(item))
    return views


def sum_adaptive_cell_run_estimate_view(view: AdaptiveCellRunEstimateView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


def adaptive_cell_run_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_adaptive_cell_run_estimate(score: float) -> str:
    """Names the band a adaptive cell run estimate score falls in."""
    if score < 5.7:
        return "elevated"
    if score < 9.1:
        return "low"
    if score < 48.3:
        return "high"
    return "ok"


def probe_adaptive_cell_run_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-cell-run-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_cell_run_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
