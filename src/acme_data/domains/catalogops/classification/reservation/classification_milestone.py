"""Classification milestones: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ClassificationMilestoneStatus(StrEnum):
    """Where a classification milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ClassificationMilestone:
    """A classification milestone. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    grace_days: int
    contact_email: str
    summary: str
    status: ClassificationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ClassificationMilestoneStatus) -> bool:
        match self.status:
            case ClassificationMilestoneStatus.NEW:
                return next_ == ClassificationMilestoneStatus.FAILED
            case ClassificationMilestoneStatus.QUEUED:
                return next_ == ClassificationMilestoneStatus.FAILED
            case ClassificationMilestoneStatus.RUNNING:
                match next_:
                    case ClassificationMilestoneStatus.FAILED:
                        return True
                return False
            case ClassificationMilestoneStatus.DONE:
                match next_:
                    case ClassificationMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'classification milestone'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.priority), 2)

    def copy(self) -> ClassificationMilestone:
        return ClassificationMilestone(
            code=self.code,
            title=self.title,
            priority=self.priority,
            grace_days=self.grace_days,
            contact_email=self.contact_email,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_milestone(code: str, title: str) -> ClassificationMilestone:
    """Starts a classification milestone in status new."""
    return ClassificationMilestone(
        code=code,
        title=title,
        priority=0,
        grace_days=0,
        contact_email="",
        summary="",
        status=ClassificationMilestoneStatus.NEW,
    )


class ClassificationMilestoneRule(Protocol):
    """A rule a classification milestone must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationMilestone) -> list[str]: ...


@dataclass
class ClassificationMilestoneContactEmailLengthRule:
    max_length: int

    def check(self, item: ClassificationMilestone) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: ClassificationMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationMilestoneRequiredTitleRule:
    message: str

    def check(self, item: ClassificationMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationMilestoneValidator:
    """Runs every rule of a classification milestone."""

    rules: list[ClassificationMilestoneRule]

    def validate(self, item: ClassificationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_milestone_validator() -> ClassificationMilestoneValidator:
    return ClassificationMilestoneValidator(
        rules=[ClassificationMilestoneContactEmailLengthRule(max_length=1000), ClassificationMilestoneTitleLengthRule(max_length=64), ClassificationMilestoneRequiredTitleRule(message="classification milestone needs this field")],
    )


class ClassificationMilestoneAdjuster(Protocol):
    """One step of the classification milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationMilestone, value: float) -> float: ...


@dataclass
class TieredClassificationMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumClassificationMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapClassificationMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingClassificationMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ClassificationMilestoneEngine:
    """Runs the classification milestone steps in order and keeps a trace of each."""

    steps: list[ClassificationMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ClassificationMilestone) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_classification_milestone_engine() -> ClassificationMilestoneEngine:
    return ClassificationMilestoneEngine(
        steps=[TieredClassificationMilestoneAdjuster(bounds=[1071.0, 2942.0, 4495.0], rates=[0.9, 0.88, 0.95]), MinimumClassificationMilestoneAdjuster(minimum=42.6), CapClassificationMilestoneAdjuster(cap=30503.0), RoundingClassificationMilestoneAdjuster(step=1.0)],
        trace=[],
        floor=1.6,
        ceiling=30114.0,
    )


@dataclass
class ClassificationMilestoneView:
    """How screens and exports show a classification milestone."""

    code_text: str
    title: str
    priority: str
    grace_days_text: str
    contact_email: str
    summary: str
    status_label: str


def to_classification_milestone_view(item: ClassificationMilestone) -> ClassificationMilestoneView:
    return ClassificationMilestoneView(
        code_text=item.code,
        title=item.title,
        priority=str(item.priority),
        grace_days_text=str(item.grace_days),
        contact_email=truncate(item.contact_email, 80),
        summary=truncate(item.summary, 64),
        status_label=f"{item.status}".upper(),
    )


def to_classification_milestone_views(items: list[ClassificationMilestone]) -> list[ClassificationMilestoneView]:
    views: list[ClassificationMilestoneView] = []
    for item in items:
        views.append(to_classification_milestone_view(item))
    return views


def sum_classification_milestone_view(view: ClassificationMilestoneView) -> float:
    parsed_priority = int(view.priority)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_priority) + float(parsed_grace_days)


def classification_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_classification_milestone(score: float) -> str:
    """Names the band a classification milestone score falls in."""
    if score < 18.7:
        return "elevated"
    if score < 19.9:
        return "watch"
    if score < 35.1:
        return "minimal"
    if score < 42.7:
        return "medium"
    return "ok"
