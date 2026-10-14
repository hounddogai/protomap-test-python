"""Primary view assignments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PrimaryViewAssignmentStatus(StrEnum):
    """Where a primary view assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryViewAssignment:
    """A primary view assignment. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    schema_version: int
    source: str
    attributes: dict[str, str]
    locale: str
    description: str
    approved: bool
    accuracy: float
    status: PrimaryViewAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryViewAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryViewAssignmentStatus) -> bool:
        match self.status:
            case PrimaryViewAssignmentStatus.NEW:
                match next_:
                    case PrimaryViewAssignmentStatus.QUEUED | PrimaryViewAssignmentStatus.DONE:
                        return True
                return False
            case PrimaryViewAssignmentStatus.QUEUED:
                return next_ == PrimaryViewAssignmentStatus.DONE
            case PrimaryViewAssignmentStatus.RUNNING:
                return next_ == PrimaryViewAssignmentStatus.DONE or next_ == PrimaryViewAssignmentStatus.FAILED
            case PrimaryViewAssignmentStatus.DONE:
                match next_:
                    case PrimaryViewAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryViewAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary view assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'primary view assignment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.schema_version) * self.accuracy, 2)

    def copy(self) -> PrimaryViewAssignment:
        return PrimaryViewAssignment(
            code=self.code,
            title=self.title,
            category=self.category,
            schema_version=self.schema_version,
            source=self.source,
            attributes=self.attributes,
            locale=self.locale,
            description=self.description,
            approved=self.approved,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_view_assignment(code: str, title: str) -> PrimaryViewAssignment:
    """Starts a primary view assignment in status new."""
    return PrimaryViewAssignment(
        code=code,
        title=title,
        category="",
        schema_version=0,
        source="",
        attributes={},
        locale="",
        description="",
        approved=False,
        accuracy=0.0,
        status=PrimaryViewAssignmentStatus.NEW,
    )


class PrimaryViewAssignmentRule(Protocol):
    """A rule a primary view assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryViewAssignment) -> list[str]: ...


@dataclass
class PrimaryViewAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryViewAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryViewAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryViewAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryViewAssignmentSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryViewAssignment) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryViewAssignmentValidator:
    """Runs every rule of a primary view assignment."""

    rules: list[PrimaryViewAssignmentRule]

    def validate(self, item: PrimaryViewAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryViewAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryViewAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_view_assignment_validator() -> PrimaryViewAssignmentValidator:
    return PrimaryViewAssignmentValidator(
        rules=[PrimaryViewAssignmentCodeLengthRule(max_length=3600), PrimaryViewAssignmentTitleLengthRule(max_length=255), PrimaryViewAssignmentSchemaVersionRangeRule(min=32, max=32)],
    )


class PrimaryViewAssignmentStep(Protocol):
    """One step of the primary view assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryViewAssignment, value: float) -> float: ...


@dataclass
class MinimumPrimaryViewAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryViewAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPrimaryViewAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryViewAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryViewAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryViewAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryPrimaryViewAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryViewAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryViewAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryViewAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryViewAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryViewAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryViewAssignmentEngine:
    """Runs the primary view assignment steps in order and keeps a trace of each."""

    steps: list[PrimaryViewAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryViewAssignment) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[PrimaryViewAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_view_assignment_engine(flags: Registry) -> PrimaryViewAssignmentEngine:
    return PrimaryViewAssignmentEngine(
        steps=[MinimumPrimaryViewAssignmentAdjuster(minimum=8.1), FlaggedPrimaryViewAssignmentAdjuster(flags=flags, flag="primary-view-assignment-scheduled", percent=2.2), RoundingPrimaryViewAssignmentAdjuster(step=1.0), CategoryPrimaryViewAssignmentAdjuster(factors={"retail": 0.99, "north": 1.2}), PercentPrimaryViewAssignmentAdjuster(percent=24.3), TieredPrimaryViewAssignmentAdjuster(bounds=[1660.0, 4863.0, 5955.0], rates=[0.88, 0.9, 1.12])],
        trace=[],
        floor=2.6,
        ceiling=21067.5,
    )


def primary_view_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def primary_view_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
