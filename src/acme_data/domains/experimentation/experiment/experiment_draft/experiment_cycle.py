"""Experiment cycles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ExperimentCycleStatus(StrEnum):
    """Where a experiment cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExperimentCycle:
    """The record of a experiment cycle and its current status."""

    code: str
    title: str
    notes: str
    margin: float
    model_id: str
    visible: bool
    status: ExperimentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentCycleStatus) -> bool:
        match self.status:
            case ExperimentCycleStatus.CREATED:
                match next_:
                    case ExperimentCycleStatus.PUBLISHED | ExperimentCycleStatus.RETIRED:
                        return True
                return False
            case ExperimentCycleStatus.VALIDATED:
                return next_ == ExperimentCycleStatus.PUBLISHED or next_ == ExperimentCycleStatus.RETIRED
            case ExperimentCycleStatus.PUBLISHED:
                return next_ == ExperimentCycleStatus.RETIRED
        return False

    def move_to(self, next_: ExperimentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> ExperimentCycle:
        return ExperimentCycle(
            code=self.code,
            title=self.title,
            notes=self.notes,
            margin=self.margin,
            model_id=self.model_id,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_experiment_cycle(code: str, title: str) -> ExperimentCycle:
    """Starts a experiment cycle in status created."""
    return ExperimentCycle(
        code=code,
        title=title,
        notes="",
        margin=0.0,
        model_id="",
        visible=False,
        status=ExperimentCycleStatus.CREATED,
    )


class ExperimentCycleRule(Protocol):
    """A rule a experiment cycle must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentCycle) -> list[str]: ...


@dataclass
class ExperimentCycleRequiredModelIdRule:
    message: str

    def check(self, item: ExperimentCycle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentCycleCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentCycleModelIdLengthRule:
    max_length: int

    def check(self, item: ExperimentCycle) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentCycleRequiredNotesRule:
    message: str

    def check(self, item: ExperimentCycle) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentCycleTitleLengthRule:
    max_length: int

    def check(self, item: ExperimentCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentCycleCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentCycleValidator:
    """Runs every rule of a experiment cycle."""

    rules: list[ExperimentCycleRule]

    def validate(self, item: ExperimentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_cycle_validator() -> ExperimentCycleValidator:
    return ExperimentCycleValidator(
        rules=[ExperimentCycleRequiredModelIdRule(message="experiment cycle needs this field"), ExperimentCycleCodeLengthRule(max_length=16), ExperimentCycleModelIdLengthRule(max_length=1000), ExperimentCycleRequiredNotesRule(message="experiment cycle needs an entry"), ExperimentCycleTitleLengthRule(max_length=64), ExperimentCycleCodePrefixRule(prefix="OPS")],
    )


class ExperimentCycleFactor(Protocol):
    """One step of the experiment cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentCycle, value: float) -> float: ...


@dataclass
class TitleExperimentCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExperimentCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExperimentCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExperimentCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExperimentCycleMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ExperimentCycle, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FlaggedExperimentCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentCycleEngine:
    """Runs the experiment cycle steps in order and keeps a trace of each."""

    steps: list[ExperimentCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExperimentCycle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_experiment_cycle_engine(flags: Registry) -> ExperimentCycleEngine:
    return ExperimentCycleEngine(
        steps=[TitleExperimentCycleAdjuster(factors={"retail": 1.22}), RoundingExperimentCycleAdjuster(step=0.05), TieredExperimentCycleAdjuster(bounds=[453.0, 4102.0, 8655.0, 8757.0], rates=[1.14, 1.16, 0.92, 1.0]), ExperimentCycleMarginOffsetAdjuster(weight=1.4), FlaggedExperimentCycleAdjuster(flags=flags, flag="experiment-cycle-regional", percent=-10.0)],
        trace=[],
        floor=3.2,
        ceiling=29286.8,
    )


@dataclass
class ExperimentCycleView:
    """How screens and exports show a experiment cycle."""

    code_text: str
    title: str
    notes: str
    margin_text: str
    model_id_text: str
    visible_text: str
    status_label: str


def to_experiment_cycle_view(item: ExperimentCycle) -> ExperimentCycleView:
    return ExperimentCycleView(
        code_text=item.code,
        title=item.title,
        notes=item.notes,
        margin_text=format(item.margin, ".2f"),
        model_id_text=item.model_id,
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_experiment_cycle_views(items: list[ExperimentCycle]) -> list[ExperimentCycleView]:
    views: list[ExperimentCycleView] = []
    for item in items:
        views.append(to_experiment_cycle_view(item))
    return views


def sum_experiment_cycle_view(view: ExperimentCycleView) -> float:
    parsed_margin = float(view.margin_text)
    return parsed_margin


def experiment_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def experiment_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def experiment_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
