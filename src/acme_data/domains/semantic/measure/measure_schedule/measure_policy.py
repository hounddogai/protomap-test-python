"""Measure policies: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MeasurePolicyStatus(StrEnum):
    """Where a measure policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MeasurePolicy:
    """A measure policy as the measure team keeps it."""

    code: str
    label: str
    ratio: float
    active: bool
    sequence: int
    minimum: float
    schema_version: int
    status: MeasurePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasurePolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MeasurePolicyStatus) -> bool:
        match self.status:
            case MeasurePolicyStatus.PROPOSED:
                return next_ == MeasurePolicyStatus.REJECTED or next_ == MeasurePolicyStatus.WITHDRAWN
            case MeasurePolicyStatus.APPROVED:
                match next_:
                    case MeasurePolicyStatus.REJECTED:
                        return True
                return False
            case MeasurePolicyStatus.REJECTED:
                return next_ == MeasurePolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: MeasurePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) * self.minimum, 2)

    def copy(self) -> MeasurePolicy:
        return MeasurePolicy(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            active=self.active,
            sequence=self.sequence,
            minimum=self.minimum,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_measure_policy(code: str, label: str) -> MeasurePolicy:
    """Starts a measure policy in status proposed."""
    return MeasurePolicy(
        code=code,
        label=label,
        ratio=0.0,
        active=False,
        sequence=0,
        minimum=0.0,
        schema_version=0,
        status=MeasurePolicyStatus.PROPOSED,
    )


class MeasurePolicyRule(Protocol):
    """A rule a measure policy must pass. Check returns its problems, or none."""

    def check(self, item: MeasurePolicy) -> list[str]: ...


@dataclass
class MeasurePolicyRatioRangeRule:
    min: float
    max: float

    def check(self, item: MeasurePolicy) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class MeasurePolicyCodePrefixRule:
    prefix: str

    def check(self, item: MeasurePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasurePolicySequenceRangeRule:
    min: int
    max: int

    def check(self, item: MeasurePolicy) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class MeasurePolicyMinimumRangeRule:
    min: float
    max: float

    def check(self, item: MeasurePolicy) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class MeasurePolicyLabelLengthRule:
    max_length: int

    def check(self, item: MeasurePolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasurePolicyValidator:
    """Runs every rule of a measure policy."""

    rules: list[MeasurePolicyRule]

    def validate(self, item: MeasurePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasurePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasurePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_policy_validator() -> MeasurePolicyValidator:
    return MeasurePolicyValidator(
        rules=[MeasurePolicyRatioRangeRule(min=2.0, max=4859.8), MeasurePolicyCodePrefixRule(prefix="X"), MeasurePolicySequenceRangeRule(min=255, max=1000), MeasurePolicyMinimumRangeRule(min=9.0, max=3063.1), MeasurePolicyLabelLengthRule(max_length=255)],
    )


class MeasurePolicyAdjuster(Protocol):
    """One step of the measure policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasurePolicy, value: float) -> float: ...


@dataclass
class RoundingMeasurePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasurePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMeasurePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasurePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelMeasurePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: MeasurePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentMeasurePolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasurePolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasurePolicySchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: MeasurePolicy, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MeasurePolicyEngine:
    """Runs the measure policy steps in order and keeps a trace of each."""

    steps: list[MeasurePolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MeasurePolicy) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[MeasurePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_measure_policy_engine() -> MeasurePolicyEngine:
    return MeasurePolicyEngine(
        steps=[RoundingMeasurePolicyAdjuster(step=5.0), MinimumMeasurePolicyAdjuster(minimum=37.9), LabelMeasurePolicyAdjuster(factors={"retail": 0.74, "west": 0.74, "south": 1.27}), PercentMeasurePolicyAdjuster(percent=-1.8), MeasurePolicySchemaVersionOffsetAdjuster(weight=1.8)],
        trace=[],
        floor=1.7,
        ceiling=94130.7,
    )


@dataclass
class MeasurePolicyView:
    """How screens and exports show a measure policy."""

    code: str
    label_text: str
    ratio: str
    active: str
    sequence: str
    minimum: str
    schema_version: str
    status_label: str


def to_measure_policy_view(item: MeasurePolicy) -> MeasurePolicyView:
    return MeasurePolicyView(
        code=truncate(item.code, 40),
        label_text=item.label,
        ratio=format(item.ratio, ".2f"),
        active=f"{item.active}",
        sequence=str(item.sequence),
        minimum=format(item.minimum, ".2f"),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_measure_policy_views(items: list[MeasurePolicy]) -> list[MeasurePolicyView]:
    views: list[MeasurePolicyView] = []
    for item in items:
        views.append(to_measure_policy_view(item))
    return views


def sum_measure_policy_view(view: MeasurePolicyView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_sequence = int(view.sequence)
    parsed_minimum = float(view.minimum)
    return parsed_ratio + float(parsed_sequence) + parsed_minimum


def probe_measure_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
