"""Training run templates: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.batch.training_run_manifest import (
    TrainingRunManifest,
    training_run_manifest_weight,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TrainingRunTemplateStatus(StrEnum):
    """Where a training run template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TrainingRunTemplate:
    """The record of a training run template and its current status."""

    code: str
    name: str
    margin: float
    job_id: str
    phone: str
    watermark: int
    accuracy: float
    score: float
    status: TrainingRunTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunTemplateStatus) -> bool:
        match self.status:
            case TrainingRunTemplateStatus.CREATED:
                return next_ == TrainingRunTemplateStatus.VALIDATED or next_ == TrainingRunTemplateStatus.RETIRED
            case TrainingRunTemplateStatus.VALIDATED:
                match next_:
                    case TrainingRunTemplateStatus.RETIRED:
                        return True
                return False
            case TrainingRunTemplateStatus.PUBLISHED:
                return next_ == TrainingRunTemplateStatus.RETIRED
        return False

    def move_to(self, next_: TrainingRunTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(self.accuracy * float(self.watermark), 2)

    def copy(self) -> TrainingRunTemplate:
        return TrainingRunTemplate(
            code=self.code,
            name=self.name,
            margin=self.margin,
            job_id=self.job_id,
            phone=self.phone,
            watermark=self.watermark,
            accuracy=self.accuracy,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_template(code: str, name: str) -> TrainingRunTemplate:
    """Starts a training run template in status created."""
    return TrainingRunTemplate(
        code=code,
        name=name,
        margin=0.0,
        job_id="",
        phone="",
        watermark=0,
        accuracy=0.0,
        score=0.0,
        status=TrainingRunTemplateStatus.CREATED,
    )


class TrainingRunTemplateRule(Protocol):
    """A rule a training run template must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunTemplate) -> list[str]: ...


@dataclass
class TrainingRunTemplatePhoneLengthRule:
    max_length: int

    def check(self, item: TrainingRunTemplate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunTemplateAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: TrainingRunTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is not allowed"]
        return []


@dataclass
class TrainingRunTemplateWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunTemplate) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunTemplateRequiredJobIdRule:
    message: str

    def check(self, item: TrainingRunTemplate) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunTemplateRequiredPhoneRule:
    message: str

    def check(self, item: TrainingRunTemplate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunTemplateValidator:
    """Runs every rule of a training run template."""

    rules: list[TrainingRunTemplateRule]

    def validate(self, item: TrainingRunTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_template_validator() -> TrainingRunTemplateValidator:
    return TrainingRunTemplateValidator(
        rules=[TrainingRunTemplatePhoneLengthRule(max_length=16), TrainingRunTemplateAllowedPhoneRule(allowed=["seasonal"]), TrainingRunTemplateWatermarkRangeRule(min=1000, max=3600), TrainingRunTemplateRequiredJobIdRule(message="training run template needs this field"), TrainingRunTemplateRequiredPhoneRule(message="training run template needs an entry")],
    )


class TrainingRunTemplateModifier(Protocol):
    """One step of the training run template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunTemplate, value: float) -> float: ...


@dataclass
class RoundingTrainingRunTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTrainingRunTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTrainingRunTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTrainingRunTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TrainingRunTemplateEngine:
    """Runs the training run template steps in order and keeps a trace of each."""

    steps: list[TrainingRunTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TrainingRunTemplate) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_training_run_template_engine(flags: Registry) -> TrainingRunTemplateEngine:
    return TrainingRunTemplateEngine(
        steps=[RoundingTrainingRunTemplateAdjuster(step=0.25), CapTrainingRunTemplateAdjuster(cap=26515.0), FlaggedTrainingRunTemplateAdjuster(flags=flags, flag="training-run-template-strict", percent=6.8), TieredTrainingRunTemplateAdjuster(bounds=[7924.0, 8434.0, 9987.0], rates=[1.19, 0.89, 0.81])],
        trace=[],
        floor=0.9,
        ceiling=91799.0,
    )


@dataclass
class TrainingRunTemplateView:
    """How screens and exports show a training run template."""

    code: str
    name: str
    margin_text: str
    job_id: str
    phone_text: str
    watermark: str
    accuracy_text: str
    score: str
    status_label: str


def to_training_run_template_view(item: TrainingRunTemplate) -> TrainingRunTemplateView:
    return TrainingRunTemplateView(
        code=item.code,
        name=item.name,
        margin_text=format(item.margin, ".2f"),
        job_id=item.job_id,
        phone_text=item.phone,
        watermark=str(item.watermark),
        accuracy_text=format(item.accuracy, ".2f"),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_template_views(items: list[TrainingRunTemplate]) -> list[TrainingRunTemplateView]:
    views: list[TrainingRunTemplateView] = []
    for item in items:
        views.append(to_training_run_template_view(item))
    return views


def sum_training_run_template_view(view: TrainingRunTemplateView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_watermark = int(view.watermark)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_margin + float(parsed_watermark) + parsed_accuracy


def training_run_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63938.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63938.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_training_run_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_training_run_manifests_for_template(items: list[TrainingRunManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_training_run_templates_from_manifest(items: list[TrainingRunManifest]) -> list[TrainingRunTemplate]:
    out: list[TrainingRunTemplate] = []
    for item in items:
        derived = new_training_run_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_training_run_template(item: TrainingRunTemplate) -> float:
    return training_run_manifest_weight(9, True)
