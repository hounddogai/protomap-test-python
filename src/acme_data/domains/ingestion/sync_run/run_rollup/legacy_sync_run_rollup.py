"""Legacy sync run rollups: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LegacySyncRunRollupStatus(StrEnum):
    """Where a legacy sync run rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacySyncRunRollup:
    """A legacy sync run rollup. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    floor_value: float
    score: float
    locale: str
    owner_id: str
    channel: str
    unit: str
    margin: float
    status: LegacySyncRunRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacySyncRunRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacySyncRunRollupStatus) -> bool:
        match self.status:
            case LegacySyncRunRollupStatus.CREATED:
                return next_ == LegacySyncRunRollupStatus.VALIDATED or next_ == LegacySyncRunRollupStatus.PUBLISHED
            case LegacySyncRunRollupStatus.VALIDATED:
                match next_:
                    case LegacySyncRunRollupStatus.PUBLISHED | LegacySyncRunRollupStatus.RETIRED:
                        return True
                return False
            case LegacySyncRunRollupStatus.PUBLISHED:
                return next_ == LegacySyncRunRollupStatus.RETIRED
        return False

    def move_to(self, next_: LegacySyncRunRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy sync run rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.duration_minutes) * self.score, 2)

    def copy(self) -> LegacySyncRunRollup:
        return LegacySyncRunRollup(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            floor_value=self.floor_value,
            score=self.score,
            locale=self.locale,
            owner_id=self.owner_id,
            channel=self.channel,
            unit=self.unit,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_sync_run_rollup(code: str, label: str) -> LegacySyncRunRollup:
    """Starts a legacy sync run rollup in status created."""
    return LegacySyncRunRollup(
        code=code,
        label=label,
        duration_minutes=0,
        floor_value=0.0,
        score=0.0,
        locale="",
        owner_id="",
        channel="",
        unit="",
        margin=0.0,
        status=LegacySyncRunRollupStatus.CREATED,
    )


class LegacySyncRunRollupRule(Protocol):
    """A rule a legacy sync run rollup must pass. Check returns its problems, or none."""

    def check(self, item: LegacySyncRunRollup) -> list[str]: ...


@dataclass
class LegacySyncRunRollupScoreRangeRule:
    min: float
    max: float

    def check(self, item: LegacySyncRunRollup) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class LegacySyncRunRollupRequiredLabelRule:
    message: str

    def check(self, item: LegacySyncRunRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySyncRunRollupRequiredLocaleRule:
    message: str

    def check(self, item: LegacySyncRunRollup) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySyncRunRollupLocaleLengthRule:
    max_length: int

    def check(self, item: LegacySyncRunRollup) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacySyncRunRollupCodeLengthRule:
    max_length: int

    def check(self, item: LegacySyncRunRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacySyncRunRollupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LegacySyncRunRollup) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class LegacySyncRunRollupValidator:
    """Runs every rule of a legacy sync run rollup."""

    rules: list[LegacySyncRunRollupRule]

    def validate(self, item: LegacySyncRunRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacySyncRunRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacySyncRunRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_sync_run_rollup_validator() -> LegacySyncRunRollupValidator:
    return LegacySyncRunRollupValidator(
        rules=[LegacySyncRunRollupScoreRangeRule(min=5.1, max=716.7), LegacySyncRunRollupRequiredLabelRule(message="legacy sync run rollup needs an entry"), LegacySyncRunRollupRequiredLocaleRule(message="legacy sync run rollup needs a value"), LegacySyncRunRollupLocaleLengthRule(max_length=64), LegacySyncRunRollupCodeLengthRule(max_length=16), LegacySyncRunRollupDurationMinutesRangeRule(min=64, max=255)],
    )


class LegacySyncRunRollupModifier(Protocol):
    """One step of the legacy sync run rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacySyncRunRollup, value: float) -> float: ...


@dataclass
class LegacySyncRunRollupFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LegacySyncRunRollup, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentLegacySyncRunRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacySyncRunRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacySyncRunRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacySyncRunRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacySyncRunRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacySyncRunRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacySyncRunRollupEngine:
    """Runs the legacy sync run rollup steps in order and keeps a trace of each."""

    steps: list[LegacySyncRunRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacySyncRunRollup) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacySyncRunRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_sync_run_rollup_engine(flags: Registry) -> LegacySyncRunRollupEngine:
    return LegacySyncRunRollupEngine(
        steps=[LegacySyncRunRollupFloorValueOffsetAdjuster(weight=0.58), PercentLegacySyncRunRollupAdjuster(percent=24.0), FlaggedLegacySyncRunRollupAdjuster(flags=flags, flag="legacy-sync-run-rollup-lenient", percent=8.6), RoundingLegacySyncRunRollupAdjuster(step=0.05)],
        trace=[],
        floor=3.9,
        ceiling=9537.6,
    )


def legacy_sync_run_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def legacy_sync_run_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
