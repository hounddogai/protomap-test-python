"""Global experiment summaries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalExperimentSummaryStatus(StrEnum):
    """Where a global experiment summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalExperimentSummary:
    """A global experiment summary as the experiment team keeps it."""

    code: str
    title: str
    dataset_id: str
    priority: int
    approved: bool
    starts_at: int
    model_id: str
    label: str
    created_at: int
    phone: str
    status: GlobalExperimentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExperimentSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalExperimentSummaryStatus) -> bool:
        match self.status:
            case GlobalExperimentSummaryStatus.REQUESTED:
                match next_:
                    case GlobalExperimentSummaryStatus.REVOKED | GlobalExperimentSummaryStatus.EXPIRED:
                        return True
                return False
            case GlobalExperimentSummaryStatus.GRANTED:
                return next_ == GlobalExperimentSummaryStatus.REVOKED or next_ == GlobalExperimentSummaryStatus.EXPIRED
            case GlobalExperimentSummaryStatus.REVOKED:
                match next_:
                    case GlobalExperimentSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExperimentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global experiment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global experiment summary'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.starts_at) * float(self.created_at), 2)

    def copy(self) -> GlobalExperimentSummary:
        return GlobalExperimentSummary(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            priority=self.priority,
            approved=self.approved,
            starts_at=self.starts_at,
            model_id=self.model_id,
            label=self.label,
            created_at=self.created_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_experiment_summary(code: str, title: str) -> GlobalExperimentSummary:
    """Starts a global experiment summary in status requested."""
    return GlobalExperimentSummary(
        code=code,
        title=title,
        dataset_id="",
        priority=0,
        approved=False,
        starts_at=0,
        model_id="",
        label="",
        created_at=0,
        phone="",
        status=GlobalExperimentSummaryStatus.REQUESTED,
    )


class GlobalExperimentSummaryRule(Protocol):
    """A rule a global experiment summary must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExperimentSummary) -> list[str]: ...


@dataclass
class GlobalExperimentSummaryDatasetIdLengthRule:
    max_length: int

    def check(self, item: GlobalExperimentSummary) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExperimentSummaryModelIdLengthRule:
    max_length: int

    def check(self, item: GlobalExperimentSummary) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExperimentSummaryRequiredTitleRule:
    message: str

    def check(self, item: GlobalExperimentSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExperimentSummaryRequiredDatasetIdRule:
    message: str

    def check(self, item: GlobalExperimentSummary) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExperimentSummaryValidator:
    """Runs every rule of a global experiment summary."""

    rules: list[GlobalExperimentSummaryRule]

    def validate(self, item: GlobalExperimentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalExperimentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExperimentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_experiment_summary_validator() -> GlobalExperimentSummaryValidator:
    return GlobalExperimentSummaryValidator(
        rules=[GlobalExperimentSummaryDatasetIdLengthRule(max_length=80), GlobalExperimentSummaryModelIdLengthRule(max_length=86400), GlobalExperimentSummaryRequiredTitleRule(message="global experiment summary needs an entry"), GlobalExperimentSummaryRequiredDatasetIdRule(message="global experiment summary needs a value")],
    )


class GlobalExperimentSummaryFactor(Protocol):
    """One step of the global experiment summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExperimentSummary, value: float) -> float: ...


@dataclass
class RoundingGlobalExperimentSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalExperimentSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalExperimentSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExperimentSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleGlobalExperimentSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalExperimentSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalExperimentSummaryCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: GlobalExperimentSummary, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedGlobalExperimentSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalExperimentSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalExperimentSummaryEngine:
    """Runs the global experiment summary steps in order and keeps a trace of each."""

    steps: list[GlobalExperimentSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalExperimentSummary) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalExperimentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_experiment_summary_engine(flags: Registry) -> GlobalExperimentSummaryEngine:
    return GlobalExperimentSummaryEngine(
        steps=[RoundingGlobalExperimentSummaryAdjuster(step=0.1), CapGlobalExperimentSummaryAdjuster(cap=31470.0), TitleGlobalExperimentSummaryAdjuster(factors={"north": 0.79, "central": 0.98}), GlobalExperimentSummaryCreatedAtOffsetAdjuster(weight=1.1), FlaggedGlobalExperimentSummaryAdjuster(flags=flags, flag="global-experiment-summary-adaptive", percent=4.7)],
        trace=[],
        floor=1.5,
        ceiling=94917.8,
    )


@dataclass
class GlobalExperimentSummaryView:
    """How screens and exports show a global experiment summary."""

    code_text: str
    title: str
    dataset_id: str
    priority: str
    approved: str
    starts_at_text: str
    model_id: str
    label: str
    created_at: str
    phone_text: str
    status_label: str


def to_global_experiment_summary_view(item: GlobalExperimentSummary) -> GlobalExperimentSummaryView:
    return GlobalExperimentSummaryView(
        code_text=truncate(item.code, 64),
        title=item.title,
        dataset_id=item.dataset_id,
        priority=str(item.priority),
        approved=f"{item.approved}",
        starts_at_text=str(item.starts_at),
        model_id=item.model_id,
        label=truncate(item.label, 64),
        created_at=str(item.created_at),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_global_experiment_summary_views(items: list[GlobalExperimentSummary]) -> list[GlobalExperimentSummaryView]:
    views: list[GlobalExperimentSummaryView] = []
    for item in items:
        views.append(to_global_experiment_summary_view(item))
    return views


def sum_global_experiment_summary_view(view: GlobalExperimentSummaryView) -> float:
    parsed_priority = int(view.priority)
    parsed_starts_at = int(view.starts_at_text)
    parsed_created_at = int(view.created_at)
    return float(parsed_priority) + float(parsed_starts_at) + float(parsed_created_at)


def normalize_global_experiment_summary_code(code: str) -> str:
    """Puts a global experiment summary code in its canonical GES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GES-"):
        return clean
    return f"GES-{clean.replace(' ', '-')}"


def classify_global_experiment_summary(score: float) -> str:
    """Names the band a global experiment summary score falls in."""
    if score < 52.7:
        return "low"
    if score < 59.5:
        return "minimal"
    if score < 76.7:
        return "ok"
    if score < 98.3:
        return "watch"
    return "medium"
