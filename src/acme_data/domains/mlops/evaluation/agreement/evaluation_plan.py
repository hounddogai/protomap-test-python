"""Evaluation plans: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class EvaluationPlanStatus(StrEnum):
    """Where a evaluation plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class EvaluationPlan:
    """A evaluation plan. Its code is unique within a tenant."""

    code: str
    title: str
    dataset_id: str
    grace_days: int
    revision: int
    sample_rate: float
    ceiling: float
    contact_email: str
    status: EvaluationPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: EvaluationPlanStatus) -> bool:
        match self.status:
            case EvaluationPlanStatus.IDLE:
                match next_:
                    case EvaluationPlanStatus.DRAINING:
                        return True
                return False
            case EvaluationPlanStatus.WARMING:
                match next_:
                    case EvaluationPlanStatus.READY | EvaluationPlanStatus.DRAINING:
                        return True
                return False
            case EvaluationPlanStatus.READY:
                return next_ == EvaluationPlanStatus.STOPPED
            case EvaluationPlanStatus.DRAINING:
                return next_ == EvaluationPlanStatus.STOPPED
        return False

    def move_to(self, next_: EvaluationPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(float(self.grace_days) + float(self.revision), 2)

    def copy(self) -> EvaluationPlan:
        return EvaluationPlan(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            grace_days=self.grace_days,
            revision=self.revision,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_plan(code: str, title: str) -> EvaluationPlan:
    """Starts a evaluation plan in status idle."""
    return EvaluationPlan(
        code=code,
        title=title,
        dataset_id="",
        grace_days=0,
        revision=0,
        sample_rate=0.0,
        ceiling=0.0,
        contact_email="",
        status=EvaluationPlanStatus.IDLE,
    )


class EvaluationPlanRule(Protocol):
    """A rule a evaluation plan must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationPlan) -> list[str]: ...


@dataclass
class EvaluationPlanCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationPlanRequiredDatasetIdRule:
    message: str

    def check(self, item: EvaluationPlan) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationPlanRequiredCodeRule:
    message: str

    def check(self, item: EvaluationPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationPlan) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class EvaluationPlanValidator:
    """Runs every rule of a evaluation plan."""

    rules: list[EvaluationPlanRule]

    def validate(self, item: EvaluationPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_plan_validator() -> EvaluationPlanValidator:
    return EvaluationPlanValidator(
        rules=[EvaluationPlanCodePrefixRule(prefix="REF"), EvaluationPlanRequiredDatasetIdRule(message="evaluation plan needs this field"), EvaluationPlanRequiredCodeRule(message="evaluation plan needs an entry"), EvaluationPlanGraceDaysRangeRule(min=80, max=86400)],
    )


class EvaluationPlanStep(Protocol):
    """One step of the evaluation plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationPlan, value: float) -> float: ...


@dataclass
class CapEvaluationPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredEvaluationPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleEvaluationPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: EvaluationPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class EvaluationPlanEngine:
    """Runs the evaluation plan steps in order and keeps a trace of each."""

    steps: list[EvaluationPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: EvaluationPlan) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_evaluation_plan_engine() -> EvaluationPlanEngine:
    return EvaluationPlanEngine(
        steps=[CapEvaluationPlanAdjuster(cap=25244.0), TieredEvaluationPlanAdjuster(bounds=[376.0, 1366.0, 4338.0, 6314.0], rates=[0.85, 1.14, 0.86, 0.97]), TitleEvaluationPlanAdjuster(factors={"online": 1.24, "east": 1.11})],
        trace=[],
        floor=4.6,
        ceiling=9187.0,
    )


@dataclass
class EvaluationPlanView:
    """How screens and exports show a evaluation plan."""

    code: str
    title: str
    dataset_id_text: str
    grace_days_text: str
    revision_text: str
    sample_rate_text: str
    ceiling: str
    contact_email_text: str
    status_label: str


def to_evaluation_plan_view(item: EvaluationPlan) -> EvaluationPlanView:
    return EvaluationPlanView(
        code=item.code,
        title=item.title,
        dataset_id_text=item.dataset_id,
        grace_days_text=str(item.grace_days),
        revision_text=str(item.revision),
        sample_rate_text=format(item.sample_rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        contact_email_text=truncate(item.contact_email, 64),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_plan_views(items: list[EvaluationPlan]) -> list[EvaluationPlanView]:
    views: list[EvaluationPlanView] = []
    for item in items:
        views.append(to_evaluation_plan_view(item))
    return views


def sum_evaluation_plan_view(view: EvaluationPlanView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_revision = int(view.revision_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_grace_days) + float(parsed_revision) + parsed_sample_rate


def classify_evaluation_plan(score: float) -> str:
    """Names the band a evaluation plan score falls in."""
    if score < 6.8:
        return "medium"
    if score < 31.1:
        return "low"
    if score < 33.9:
        return "elevated"
    if score < 74.9:
        return "watch"
    return "minimal"


def merge_evaluation_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def evaluation_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_evaluation_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
