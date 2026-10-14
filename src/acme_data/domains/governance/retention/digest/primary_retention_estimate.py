"""Primary retention estimates: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryRetentionEstimateStatus(StrEnum):
    """Where a primary retention estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryRetentionEstimate:
    """A primary retention estimate. Its code is unique within a tenant."""

    code: str
    label: str
    category: str
    ratio: float
    retries: int
    status: PrimaryRetentionEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRetentionEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRetentionEstimateStatus) -> bool:
        match self.status:
            case PrimaryRetentionEstimateStatus.CREATED:
                match next_:
                    case PrimaryRetentionEstimateStatus.PUBLISHED | PrimaryRetentionEstimateStatus.RETIRED:
                        return True
                return False
            case PrimaryRetentionEstimateStatus.VALIDATED:
                match next_:
                    case PrimaryRetentionEstimateStatus.PUBLISHED | PrimaryRetentionEstimateStatus.RETIRED:
                        return True
                return False
            case PrimaryRetentionEstimateStatus.PUBLISHED:
                match next_:
                    case PrimaryRetentionEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRetentionEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary retention estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) - self.ratio, 2)

    def copy(self) -> PrimaryRetentionEstimate:
        return PrimaryRetentionEstimate(
            code=self.code,
            label=self.label,
            category=self.category,
            ratio=self.ratio,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_retention_estimate(code: str, label: str) -> PrimaryRetentionEstimate:
    """Starts a primary retention estimate in status created."""
    return PrimaryRetentionEstimate(
        code=code,
        label=label,
        category="",
        ratio=0.0,
        retries=0,
        status=PrimaryRetentionEstimateStatus.CREATED,
    )


class PrimaryRetentionEstimateRule(Protocol):
    """A rule a primary retention estimate must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRetentionEstimate) -> list[str]: ...


@dataclass
class PrimaryRetentionEstimateCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionEstimate) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionEstimateRequiredLabelRule:
    message: str

    def check(self, item: PrimaryRetentionEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionEstimateRequiredCategoryRule:
    message: str

    def check(self, item: PrimaryRetentionEstimate) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionEstimateCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionEstimateLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionEstimateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRetentionEstimate) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRetentionEstimateValidator:
    """Runs every rule of a primary retention estimate."""

    rules: list[PrimaryRetentionEstimateRule]

    def validate(self, item: PrimaryRetentionEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryRetentionEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRetentionEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_retention_estimate_validator() -> PrimaryRetentionEstimateValidator:
    return PrimaryRetentionEstimateValidator(
        rules=[PrimaryRetentionEstimateCategoryLengthRule(max_length=255), PrimaryRetentionEstimateRequiredLabelRule(message="primary retention estimate needs a value"), PrimaryRetentionEstimateRequiredCategoryRule(message="primary retention estimate needs an entry"), PrimaryRetentionEstimateCodeLengthRule(max_length=1000), PrimaryRetentionEstimateLabelLengthRule(max_length=16), PrimaryRetentionEstimateRetriesRangeRule(min=16, max=255)],
    )


class PrimaryRetentionEstimateStep(Protocol):
    """One step of the primary retention estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRetentionEstimate, value: float) -> float: ...


@dataclass
class RoundingPrimaryRetentionEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRetentionEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryRetentionEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryRetentionEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryRetentionEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryRetentionEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryRetentionEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryRetentionEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryRetentionEstimateEngine:
    """Runs the primary retention estimate steps in order and keeps a trace of each."""

    steps: list[PrimaryRetentionEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryRetentionEstimate) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryRetentionEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_retention_estimate_engine(flags: Registry) -> PrimaryRetentionEstimateEngine:
    return PrimaryRetentionEstimateEngine(
        steps=[RoundingPrimaryRetentionEstimateAdjuster(step=0.5), FlaggedPrimaryRetentionEstimateAdjuster(flags=flags, flag="primary-retention-estimate-fallback", percent=4.1), CapPrimaryRetentionEstimateAdjuster(cap=38275.0), MinimumPrimaryRetentionEstimateAdjuster(minimum=20.0)],
        trace=[],
        floor=2.3,
        ceiling=25383.9,
    )


@dataclass
class PrimaryRetentionEstimateView:
    """How screens and exports show a primary retention estimate."""

    code: str
    label: str
    category: str
    ratio_text: str
    retries: str
    status_label: str


def to_primary_retention_estimate_view(item: PrimaryRetentionEstimate) -> PrimaryRetentionEstimateView:
    return PrimaryRetentionEstimateView(
        code=item.code,
        label=item.label,
        category=truncate(item.category, 120),
        ratio_text=format(item.ratio, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_primary_retention_estimate_views(
    items: list[PrimaryRetentionEstimate],
) -> list[PrimaryRetentionEstimateView]:
    views: list[PrimaryRetentionEstimateView] = []
    for item in items:
        views.append(to_primary_retention_estimate_view(item))
    return views


def sum_primary_retention_estimate_view(view: PrimaryRetentionEstimateView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_retries = int(view.retries)
    return parsed_ratio + float(parsed_retries)


def probe_primary_retention_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-retention-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_retention_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_primary_retention_estimate(score: float) -> str:
    """Names the band a primary retention estimate score falls in."""
    if score < 3.8:
        return "medium"
    if score < 26.4:
        return "elevated"
    if score < 80.4:
        return "critical"
    return "ok"


def merge_primary_retention_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
