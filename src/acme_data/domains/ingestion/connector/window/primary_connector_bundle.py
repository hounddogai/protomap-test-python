"""Primary connector bundles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryConnectorBundleStatus(StrEnum):
    """Where a primary connector bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryConnectorBundle:
    """A primary connector bundle. Its code is unique within a tenant."""

    code: str
    label: str
    floor_value: float
    rate: float
    score: float
    notes: str
    minimum: float
    status: PrimaryConnectorBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConnectorBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConnectorBundleStatus) -> bool:
        match self.status:
            case PrimaryConnectorBundleStatus.DRAFT:
                match next_:
                    case PrimaryConnectorBundleStatus.PENDING | PrimaryConnectorBundleStatus.ACTIVE:
                        return True
                return False
            case PrimaryConnectorBundleStatus.PENDING:
                return next_ == PrimaryConnectorBundleStatus.ACTIVE
            case PrimaryConnectorBundleStatus.ACTIVE:
                return next_ == PrimaryConnectorBundleStatus.CLOSED
            case PrimaryConnectorBundleStatus.SUSPENDED:
                return next_ == PrimaryConnectorBundleStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryConnectorBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary connector bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(self.score * self.rate, 2)

    def copy(self) -> PrimaryConnectorBundle:
        return PrimaryConnectorBundle(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            rate=self.rate,
            score=self.score,
            notes=self.notes,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_connector_bundle(code: str, label: str) -> PrimaryConnectorBundle:
    """Starts a primary connector bundle in status draft."""
    return PrimaryConnectorBundle(
        code=code,
        label=label,
        floor_value=0.0,
        rate=0.0,
        score=0.0,
        notes="",
        minimum=0.0,
        status=PrimaryConnectorBundleStatus.DRAFT,
    )


class PrimaryConnectorBundleRule(Protocol):
    """A rule a primary connector bundle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConnectorBundle) -> list[str]: ...


@dataclass
class PrimaryConnectorBundleRequiredLabelRule:
    message: str

    def check(self, item: PrimaryConnectorBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConnectorBundleNotesLengthRule:
    max_length: int

    def check(self, item: PrimaryConnectorBundle) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConnectorBundleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConnectorBundle) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class PrimaryConnectorBundleRequiredNotesRule:
    message: str

    def check(self, item: PrimaryConnectorBundle) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConnectorBundleScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConnectorBundle) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class PrimaryConnectorBundleLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryConnectorBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConnectorBundleValidator:
    """Runs every rule of a primary connector bundle."""

    rules: list[PrimaryConnectorBundleRule]

    def validate(self, item: PrimaryConnectorBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryConnectorBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConnectorBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_connector_bundle_validator() -> PrimaryConnectorBundleValidator:
    return PrimaryConnectorBundleValidator(
        rules=[PrimaryConnectorBundleRequiredLabelRule(message="primary connector bundle needs a value"), PrimaryConnectorBundleNotesLengthRule(max_length=86400), PrimaryConnectorBundleRateRangeRule(min=2.9, max=2563.2), PrimaryConnectorBundleRequiredNotesRule(message="primary connector bundle needs a value"), PrimaryConnectorBundleScoreRangeRule(min=6.7, max=1507.1), PrimaryConnectorBundleLabelLengthRule(max_length=64)],
    )


class PrimaryConnectorBundleStep(Protocol):
    """One step of the primary connector bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConnectorBundle, value: float) -> float: ...


@dataclass
class MinimumPrimaryConnectorBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryConnectorBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryConnectorBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryConnectorBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryConnectorBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryConnectorBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryConnectorBundleEngine:
    """Runs the primary connector bundle steps in order and keeps a trace of each."""

    steps: list[PrimaryConnectorBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryConnectorBundle) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryConnectorBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_connector_bundle_engine() -> PrimaryConnectorBundleEngine:
    return PrimaryConnectorBundleEngine(
        steps=[MinimumPrimaryConnectorBundleAdjuster(minimum=43.0), PercentPrimaryConnectorBundleAdjuster(percent=-7.2), RoundingPrimaryConnectorBundleAdjuster(step=5.0)],
        trace=[],
        floor=1.6,
        ceiling=25464.7,
    )


def classify_primary_connector_bundle(score: float) -> str:
    """Names the band a primary connector bundle score falls in."""
    if score < 39.4:
        return "high"
    if score < 89.0:
        return "ok"
    return "medium"


def primary_connector_bundle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def primary_connector_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82335.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82335.0:
            break
        spent += amount
        accepted += 1
    return accepted
