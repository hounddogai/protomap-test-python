"""Legacy quarantine windows: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyQuarantineWindowStatus(StrEnum):
    """Where a legacy quarantine window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyQuarantineWindow:
    """A legacy quarantine window. Its code is unique within a tenant."""

    code: str
    label: str
    floor_value: float
    schema_version: int
    sequence: int
    accuracy: float
    status: LegacyQuarantineWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQuarantineWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyQuarantineWindowStatus) -> bool:
        match self.status:
            case LegacyQuarantineWindowStatus.DRAFT:
                return next_ == LegacyQuarantineWindowStatus.PENDING or next_ == LegacyQuarantineWindowStatus.ACTIVE
            case LegacyQuarantineWindowStatus.PENDING:
                return next_ == LegacyQuarantineWindowStatus.ACTIVE
            case LegacyQuarantineWindowStatus.ACTIVE:
                match next_:
                    case LegacyQuarantineWindowStatus.SUSPENDED | LegacyQuarantineWindowStatus.CLOSED:
                        return True
                return False
            case LegacyQuarantineWindowStatus.SUSPENDED:
                return next_ == LegacyQuarantineWindowStatus.CLOSED
        return False

    def move_to(self, next_: LegacyQuarantineWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy quarantine window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(float(self.sequence) * self.accuracy, 2)

    def copy(self) -> LegacyQuarantineWindow:
        return LegacyQuarantineWindow(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            schema_version=self.schema_version,
            sequence=self.sequence,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_quarantine_window(code: str, label: str) -> LegacyQuarantineWindow:
    """Starts a legacy quarantine window in status draft."""
    return LegacyQuarantineWindow(
        code=code,
        label=label,
        floor_value=0.0,
        schema_version=0,
        sequence=0,
        accuracy=0.0,
        status=LegacyQuarantineWindowStatus.DRAFT,
    )


class LegacyQuarantineWindowRule(Protocol):
    """A rule a legacy quarantine window must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQuarantineWindow) -> list[str]: ...


@dataclass
class LegacyQuarantineWindowSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQuarantineWindow) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyQuarantineWindowAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyQuarantineWindow) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class LegacyQuarantineWindowSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQuarantineWindow) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class LegacyQuarantineWindowValidator:
    """Runs every rule of a legacy quarantine window."""

    rules: list[LegacyQuarantineWindowRule]

    def validate(self, item: LegacyQuarantineWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyQuarantineWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQuarantineWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_quarantine_window_validator() -> LegacyQuarantineWindowValidator:
    return LegacyQuarantineWindowValidator(
        rules=[LegacyQuarantineWindowSequenceRangeRule(min=120, max=1000), LegacyQuarantineWindowAccuracyRangeRule(min=3.0, max=3032.9), LegacyQuarantineWindowSchemaVersionRangeRule(min=80, max=255)],
    )


class LegacyQuarantineWindowFactor(Protocol):
    """One step of the legacy quarantine window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQuarantineWindow, value: float) -> float: ...


@dataclass
class CapLegacyQuarantineWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyQuarantineWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyQuarantineWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyQuarantineWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyQuarantineWindowAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: LegacyQuarantineWindow, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class FlaggedLegacyQuarantineWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyQuarantineWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyQuarantineWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyQuarantineWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelLegacyQuarantineWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyQuarantineWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyQuarantineWindowEngine:
    """Runs the legacy quarantine window steps in order and keeps a trace of each."""

    steps: list[LegacyQuarantineWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyQuarantineWindow) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyQuarantineWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_quarantine_window_engine(flags: Registry) -> LegacyQuarantineWindowEngine:
    return LegacyQuarantineWindowEngine(
        steps=[CapLegacyQuarantineWindowAdjuster(cap=18012.0), TieredLegacyQuarantineWindowAdjuster(bounds=[1371.0, 4276.0, 7853.0], rates=[0.84, 0.83, 1.16]), LegacyQuarantineWindowAccuracyOffsetAdjuster(weight=1.64), FlaggedLegacyQuarantineWindowAdjuster(flags=flags, flag="legacy-quarantine-window-default", percent=4.0), RoundingLegacyQuarantineWindowAdjuster(step=0.25), LabelLegacyQuarantineWindowAdjuster(factors={"online": 0.99, "east": 1.33})],
        trace=[],
        floor=4.2,
        ceiling=68863.2,
    )


@dataclass
class LegacyQuarantineWindowView:
    """How screens and exports show a legacy quarantine window."""

    code_text: str
    label: str
    floor_value_text: str
    schema_version: str
    sequence: str
    accuracy: str
    status_label: str


def to_legacy_quarantine_window_view(item: LegacyQuarantineWindow) -> LegacyQuarantineWindowView:
    return LegacyQuarantineWindowView(
        code_text=item.code,
        label=item.label,
        floor_value_text=format(item.floor_value, ".2f"),
        schema_version=str(item.schema_version),
        sequence=str(item.sequence),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_quarantine_window_views(items: list[LegacyQuarantineWindow]) -> list[LegacyQuarantineWindowView]:
    views: list[LegacyQuarantineWindowView] = []
    for item in items:
        views.append(to_legacy_quarantine_window_view(item))
    return views


def sum_legacy_quarantine_window_view(view: LegacyQuarantineWindowView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_schema_version = int(view.schema_version)
    parsed_sequence = int(view.sequence)
    return parsed_floor_value + float(parsed_schema_version) + float(parsed_sequence)


def legacy_quarantine_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_legacy_quarantine_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-quarantine-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
