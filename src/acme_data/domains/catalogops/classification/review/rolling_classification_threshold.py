"""Rolling classification thresholds: the record, its validation rules, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.default_policy_window.primary_tag_policy_milestone import (
    classify_primary_tag_policy_milestone,
)
from acme_data.domains.catalogops.tag_policy.default_policy_window.regional_tag_policy_window import (
    RegionalTagPolicyWindow,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class RollingClassificationThresholdStatus(StrEnum):
    """Where a rolling classification threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingClassificationThreshold:
    """A rolling classification threshold as the classification team keeps it."""

    code: str
    title: str
    accuracy: float
    created_at: int
    active: bool
    status: RollingClassificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationThresholdStatus) -> bool:
        match self.status:
            case RollingClassificationThresholdStatus.CREATED:
                return next_ == RollingClassificationThresholdStatus.PUBLISHED or next_ == RollingClassificationThresholdStatus.RETIRED
            case RollingClassificationThresholdStatus.VALIDATED:
                return next_ == RollingClassificationThresholdStatus.PUBLISHED
            case RollingClassificationThresholdStatus.PUBLISHED:
                match next_:
                    case RollingClassificationThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingClassificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.accuracy + float(self.created_at), 2)

    def copy(self) -> RollingClassificationThreshold:
        return RollingClassificationThreshold(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            created_at=self.created_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_classification_threshold(code: str, title: str) -> RollingClassificationThreshold:
    """Starts a rolling classification threshold in status created."""
    return RollingClassificationThreshold(
        code=code,
        title=title,
        accuracy=0.0,
        created_at=0,
        active=False,
        status=RollingClassificationThresholdStatus.CREATED,
    )


class RollingClassificationThresholdRule(Protocol):
    """A rule a rolling classification threshold must pass. Check returns its problems, or none."""

    def check(self, item: RollingClassificationThreshold) -> list[str]: ...


@dataclass
class RollingClassificationThresholdAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingClassificationThreshold) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingClassificationThresholdCodePrefixRule:
    prefix: str

    def check(self, item: RollingClassificationThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingClassificationThresholdTitleLengthRule:
    max_length: int

    def check(self, item: RollingClassificationThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationThresholdCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingClassificationThreshold) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class RollingClassificationThresholdValidator:
    """Runs every rule of a rolling classification threshold."""

    rules: list[RollingClassificationThresholdRule]

    def validate(self, item: RollingClassificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingClassificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingClassificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_classification_threshold_validator() -> RollingClassificationThresholdValidator:
    return RollingClassificationThresholdValidator(
        rules=[RollingClassificationThresholdAccuracyRangeRule(min=5.6, max=697.5), RollingClassificationThresholdCodePrefixRule(prefix="ACM"), RollingClassificationThresholdTitleLengthRule(max_length=80), RollingClassificationThresholdCreatedAtRangeRule(min=32, max=255)],
    )


class RollingClassificationThresholdAdjuster(Protocol):
    """One step of the rolling classification threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingClassificationThreshold, value: float) -> float: ...


@dataclass
class CapRollingClassificationThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingClassificationThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRollingClassificationThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingClassificationThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRollingClassificationThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingClassificationThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingClassificationThresholdEngine:
    """Runs the rolling classification threshold steps in order and keeps a trace of each."""

    steps: list[RollingClassificationThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingClassificationThreshold) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[RollingClassificationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_classification_threshold_engine() -> RollingClassificationThresholdEngine:
    return RollingClassificationThresholdEngine(
        steps=[CapRollingClassificationThresholdAdjuster(cap=49399.0), MinimumRollingClassificationThresholdAdjuster(minimum=21.8), TitleRollingClassificationThresholdAdjuster(factors={"west": 1.34, "east": 0.89, "online": 1.28})],
        trace=[],
        floor=3.3,
        ceiling=99458.7,
    )


@dataclass
class RollingClassificationThresholdView:
    """How screens and exports show a rolling classification threshold."""

    code_text: str
    title: str
    accuracy_text: str
    created_at: str
    active: str
    status_label: str


def to_rolling_classification_threshold_view(
    item: RollingClassificationThreshold,
) -> RollingClassificationThresholdView:
    return RollingClassificationThresholdView(
        code_text=item.code,
        title=item.title,
        accuracy_text=format(item.accuracy, ".2f"),
        created_at=str(item.created_at),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_classification_threshold_views(
    items: list[RollingClassificationThreshold],
) -> list[RollingClassificationThresholdView]:
    views: list[RollingClassificationThresholdView] = []
    for item in items:
        views.append(to_rolling_classification_threshold_view(item))
    return views


def sum_rolling_classification_threshold_view(view: RollingClassificationThresholdView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_created_at = int(view.created_at)
    return parsed_accuracy + float(parsed_created_at)


def rolling_classification_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81128.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81128.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_classification_threshold_code(code: str) -> str:
    """Puts a rolling classification threshold code in its canonical RCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCT-"):
        return clean
    return f"RCT-{clean.replace(' ', '-')}"


def merge_rolling_classification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_classification_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_regional_tag_policy_windows_for_threshold(items: list[RegionalTagPolicyWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_rolling_classification_thresholds_from_window(
    items: list[RegionalTagPolicyWindow],
) -> list[RollingClassificationThreshold]:
    out: list[RollingClassificationThreshold] = []
    for item in items:
        derived = new_rolling_classification_threshold(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_rolling_classification_threshold(item: RollingClassificationThreshold) -> str:
    return classify_primary_tag_policy_milestone(item.effective_volume())
