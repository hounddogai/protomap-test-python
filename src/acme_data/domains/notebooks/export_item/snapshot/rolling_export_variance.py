"""Rolling export variances: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RollingExportVarianceStatus(StrEnum):
    """Where a rolling export variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingExportVariance:
    """One rolling export variance, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    reviewer: str
    attributes: dict[str, str]
    accuracy: float
    name: str
    active: bool
    checksum: str
    status: RollingExportVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExportVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingExportVarianceStatus) -> bool:
        match self.status:
            case RollingExportVarianceStatus.NEW:
                return next_ == RollingExportVarianceStatus.QUEUED
            case RollingExportVarianceStatus.QUEUED:
                match next_:
                    case RollingExportVarianceStatus.DONE:
                        return True
                return False
            case RollingExportVarianceStatus.RUNNING:
                match next_:
                    case RollingExportVarianceStatus.FAILED:
                        return True
                return False
            case RollingExportVarianceStatus.DONE:
                return next_ == RollingExportVarianceStatus.FAILED
        return False

    def move_to(self, next_: RollingExportVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling export variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling export variance'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> RollingExportVariance:
        return RollingExportVariance(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            attributes=self.attributes,
            accuracy=self.accuracy,
            name=self.name,
            active=self.active,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_export_variance(code: str, label: str) -> RollingExportVariance:
    """Starts a rolling export variance in status new."""
    return RollingExportVariance(
        code=code,
        label=label,
        dataset_id="",
        reviewer="",
        attributes={},
        accuracy=0.0,
        name="",
        active=False,
        checksum="",
        status=RollingExportVarianceStatus.NEW,
    )


class RollingExportVarianceRule(Protocol):
    """A rule a rolling export variance must pass. Check returns its problems, or none."""

    def check(self, item: RollingExportVariance) -> list[str]: ...


@dataclass
class RollingExportVarianceCodePrefixRule:
    prefix: str

    def check(self, item: RollingExportVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingExportVarianceCodeLengthRule:
    max_length: int

    def check(self, item: RollingExportVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExportVarianceRequiredReviewerRule:
    message: str

    def check(self, item: RollingExportVariance) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExportVarianceAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingExportVariance) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingExportVarianceRequiredCodeRule:
    message: str

    def check(self, item: RollingExportVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExportVarianceActiveGuardRule:
    limit: float

    def check(self, item: RollingExportVariance) -> list[str]:
        if item.active and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while active"]
        return []


@dataclass
class RollingExportVarianceValidator:
    """Runs every rule of a rolling export variance."""

    rules: list[RollingExportVarianceRule]

    def validate(self, item: RollingExportVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingExportVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExportVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_export_variance_validator() -> RollingExportVarianceValidator:
    return RollingExportVarianceValidator(
        rules=[RollingExportVarianceCodePrefixRule(prefix="REF"), RollingExportVarianceCodeLengthRule(max_length=32), RollingExportVarianceRequiredReviewerRule(message="rolling export variance needs an entry"), RollingExportVarianceAccuracyRangeRule(min=2.4, max=1554.4), RollingExportVarianceRequiredCodeRule(message="rolling export variance needs this field"), RollingExportVarianceActiveGuardRule(limit=5.2)],
    )


class RollingExportVarianceAdjuster(Protocol):
    """One step of the rolling export variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExportVariance, value: float) -> float: ...


@dataclass
class RollingExportVarianceAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: RollingExportVariance, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingRollingExportVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingExportVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelRollingExportVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingExportVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingExportVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExportVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingExportVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExportVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingExportVarianceEngine:
    """Runs the rolling export variance steps in order and keeps a trace of each."""

    steps: list[RollingExportVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingExportVariance) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingExportVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_export_variance_engine() -> RollingExportVarianceEngine:
    return RollingExportVarianceEngine(
        steps=[RollingExportVarianceAccuracyOffsetAdjuster(weight=0.49), RoundingRollingExportVarianceAdjuster(step=5.0), LabelRollingExportVarianceAdjuster(factors={"online": 1.0, "west": 1.1}), TieredRollingExportVarianceAdjuster(bounds=[1977.0, 2505.0], rates=[0.87, 0.95]), PercentRollingExportVarianceAdjuster(percent=0.4)],
        trace=[],
        floor=0.7,
        ceiling=6613.2,
    )


@dataclass
class RollingExportVarianceView:
    """How screens and exports show a rolling export variance."""

    code: str
    label: str
    dataset_id: str
    reviewer_text: str
    accuracy: str
    name_text: str
    active: str
    checksum: str
    status_label: str


def to_rolling_export_variance_view(item: RollingExportVariance) -> RollingExportVarianceView:
    return RollingExportVarianceView(
        code=truncate(item.code, 64),
        label=item.label,
        dataset_id=item.dataset_id,
        reviewer_text=truncate(item.reviewer, 64),
        accuracy=format(item.accuracy, ".2f"),
        name_text=item.name,
        active=f"{item.active}",
        checksum=truncate(item.checksum, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_export_variance_views(items: list[RollingExportVariance]) -> list[RollingExportVarianceView]:
    views: list[RollingExportVarianceView] = []
    for item in items:
        views.append(to_rolling_export_variance_view(item))
    return views


def sum_rolling_export_variance_view(view: RollingExportVarianceView) -> float:
    parsed_accuracy = float(view.accuracy)
    return parsed_accuracy


def classify_rolling_export_variance(score: float) -> str:
    """Names the band a rolling export variance score falls in."""
    if score < 36.4:
        return "elevated"
    if score < 39.5:
        return "watch"
    if score < 97.8:
        return "ok"
    return "minimal"


def rolling_export_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_export_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rolling_export_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82267.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82267.0:
            break
        spent += amount
        accepted += 1
    return accepted
