"""Training run reviews: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.cycle.pending_evaluation_cycle import PendingEvaluationCycle
from acme_data.domains.mlops.evaluation.cycle.tiered_evaluation_bundle import tiered_evaluation_bundle_bucket
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TrainingRunReviewStatus(StrEnum):
    """Where a training run review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TrainingRunReview:
    """One training run review, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    pinned: bool
    channel: str
    window_days: int
    cost: float
    sequence: int
    grace_days: int
    category: str
    archived: bool
    status: TrainingRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunReviewStatus) -> bool:
        match self.status:
            case TrainingRunReviewStatus.REQUESTED:
                match next_:
                    case TrainingRunReviewStatus.GRANTED | TrainingRunReviewStatus.EXPIRED:
                        return True
                return False
            case TrainingRunReviewStatus.GRANTED:
                return next_ == TrainingRunReviewStatus.REVOKED
            case TrainingRunReviewStatus.REVOKED:
                match next_:
                    case TrainingRunReviewStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(float(self.grace_days) + self.cost, 2)

    def copy(self) -> TrainingRunReview:
        return TrainingRunReview(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            pinned=self.pinned,
            channel=self.channel,
            window_days=self.window_days,
            cost=self.cost,
            sequence=self.sequence,
            grace_days=self.grace_days,
            category=self.category,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_training_run_review(code: str, label: str) -> TrainingRunReview:
    """Starts a training run review in status requested."""
    return TrainingRunReview(
        code=code,
        label=label,
        freshness_hours=0,
        pinned=False,
        channel="",
        window_days=0,
        cost=0.0,
        sequence=0,
        grace_days=0,
        category="",
        archived=False,
        status=TrainingRunReviewStatus.REQUESTED,
    )


class TrainingRunReviewRule(Protocol):
    """A rule a training run review must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunReview) -> list[str]: ...


@dataclass
class TrainingRunReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TrainingRunReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class TrainingRunReviewLabelLengthRule:
    max_length: int

    def check(self, item: TrainingRunReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunReviewRequiredCategoryRule:
    message: str

    def check(self, item: TrainingRunReview) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunReviewCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunReviewRequiredChannelRule:
    message: str

    def check(self, item: TrainingRunReview) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunReviewRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunReviewValidator:
    """Runs every rule of a training run review."""

    rules: list[TrainingRunReviewRule]

    def validate(self, item: TrainingRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_review_validator() -> TrainingRunReviewValidator:
    return TrainingRunReviewValidator(
        rules=[TrainingRunReviewAllowedLabelRule(allowed=["manual", "strict", "adaptive"]), TrainingRunReviewLabelLengthRule(max_length=64), TrainingRunReviewRequiredCategoryRule(message="training run review needs a value"), TrainingRunReviewCodeLengthRule(max_length=64), TrainingRunReviewRequiredChannelRule(message="training run review needs a value"), TrainingRunReviewRequiredCodeRule(message="training run review needs this field")],
    )


class TrainingRunReviewStep(Protocol):
    """One step of the training run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunReview, value: float) -> float: ...


@dataclass
class FlaggedTrainingRunReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTrainingRunReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTrainingRunReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelTrainingRunReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: TrainingRunReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTrainingRunReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTrainingRunReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TrainingRunReviewEngine:
    """Runs the training run review steps in order and keeps a trace of each."""

    steps: list[TrainingRunReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunReview) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[TrainingRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_review_engine(flags: Registry) -> TrainingRunReviewEngine:
    return TrainingRunReviewEngine(
        steps=[FlaggedTrainingRunReviewAdjuster(flags=flags, flag="training-run-review-capped", percent=3.3), MinimumTrainingRunReviewAdjuster(minimum=32.0), RoundingTrainingRunReviewAdjuster(step=0.05), ChannelTrainingRunReviewAdjuster(factors={"north": 1.19, "online": 1.29}), PercentTrainingRunReviewAdjuster(percent=7.4), TieredTrainingRunReviewAdjuster(bounds=[270.0, 444.0, 8566.0], rates=[1.05, 1.17, 0.95])],
        trace=[],
        floor=4.9,
        ceiling=14857.3,
    )


def training_run_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78528.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78528.0:
            break
        spent += amount
        accepted += 1
    return accepted


def training_run_review_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_training_run_review_code(code: str) -> str:
    """Puts a training run review code in its canonical TRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRR-"):
        return clean
    return f"TRR-{clean.replace(' ', '-')}"


def summarize_pending_evaluation_cycles_for_review(items: list[PendingEvaluationCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_training_run_reviews_from_cycle(items: list[PendingEvaluationCycle]) -> list[TrainingRunReview]:
    out: list[TrainingRunReview] = []
    for item in items:
        derived = new_training_run_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_training_run_review(item: TrainingRunReview) -> str:
    return tiered_evaluation_bundle_bucket(item.net_total())
