"""Global certification rollups: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalCertificationRollupStatus(StrEnum):
    """Where a global certification rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalCertificationRollup:
    """One global certification rollup, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    archived: bool
    floor_value: float
    ratio: float
    country: str
    feature_name: str
    duration_minutes: int
    phone: str
    bytes_scanned: int
    status: GlobalCertificationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationRollupStatus) -> bool:
        match self.status:
            case GlobalCertificationRollupStatus.OPEN:
                match next_:
                    case GlobalCertificationRollupStatus.REOPENED | GlobalCertificationRollupStatus.ARCHIVED:
                        return True
                return False
            case GlobalCertificationRollupStatus.IN_REVIEW:
                return next_ == GlobalCertificationRollupStatus.RESOLVED or next_ == GlobalCertificationRollupStatus.ARCHIVED
            case GlobalCertificationRollupStatus.RESOLVED:
                return next_ == GlobalCertificationRollupStatus.REOPENED
            case GlobalCertificationRollupStatus.REOPENED:
                match next_:
                    case GlobalCertificationRollupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCertificationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global certification rollup'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.duration_minutes) * self.ratio, 2)

    def copy(self) -> GlobalCertificationRollup:
        return GlobalCertificationRollup(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            archived=self.archived,
            floor_value=self.floor_value,
            ratio=self.ratio,
            country=self.country,
            feature_name=self.feature_name,
            duration_minutes=self.duration_minutes,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_certification_rollup(code: str, title: str) -> GlobalCertificationRollup:
    """Starts a global certification rollup in status open."""
    return GlobalCertificationRollup(
        code=code,
        title=title,
        sample_rate=0.0,
        archived=False,
        floor_value=0.0,
        ratio=0.0,
        country="",
        feature_name="",
        duration_minutes=0,
        phone="",
        bytes_scanned=0,
        status=GlobalCertificationRollupStatus.OPEN,
    )


class GlobalCertificationRollupRule(Protocol):
    """A rule a global certification rollup must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCertificationRollup) -> list[str]: ...


@dataclass
class GlobalCertificationRollupCountryLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationRollup) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationRollupCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationRollupRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCertificationRollup) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCertificationRollupFeatureNameLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationRollup) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationRollupRequiredFeatureNameRule:
    message: str

    def check(self, item: GlobalCertificationRollup) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCertificationRollupRequiredTitleRule:
    message: str

    def check(self, item: GlobalCertificationRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCertificationRollupValidator:
    """Runs every rule of a global certification rollup."""

    rules: list[GlobalCertificationRollupRule]

    def validate(self, item: GlobalCertificationRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCertificationRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCertificationRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_certification_rollup_validator() -> GlobalCertificationRollupValidator:
    return GlobalCertificationRollupValidator(
        rules=[GlobalCertificationRollupCountryLengthRule(max_length=3600), GlobalCertificationRollupCodeLengthRule(max_length=64), GlobalCertificationRollupRatioRangeRule(min=5.2, max=1253.4), GlobalCertificationRollupFeatureNameLengthRule(max_length=1000), GlobalCertificationRollupRequiredFeatureNameRule(message="global certification rollup needs a value"), GlobalCertificationRollupRequiredTitleRule(message="global certification rollup needs this field")],
    )


class GlobalCertificationRollupFactor(Protocol):
    """One step of the global certification rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCertificationRollup, value: float) -> float: ...


@dataclass
class GlobalCertificationRollupBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: GlobalCertificationRollup, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CountryGlobalCertificationRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalCertificationRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalCertificationRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCertificationRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalCertificationRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCertificationRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCertificationRollupEngine:
    """Runs the global certification rollup steps in order and keeps a trace of each."""

    steps: list[GlobalCertificationRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalCertificationRollup) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCertificationRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_certification_rollup_engine() -> GlobalCertificationRollupEngine:
    return GlobalCertificationRollupEngine(
        steps=[GlobalCertificationRollupBytesScannedOffsetAdjuster(weight=0.78), CountryGlobalCertificationRollupAdjuster(factors={"central": 1.15, "online": 0.71}), TieredGlobalCertificationRollupAdjuster(bounds=[794.0, 9105.0], rates=[0.93, 0.82]), PercentGlobalCertificationRollupAdjuster(percent=-15.6)],
        trace=[],
        floor=1.2,
        ceiling=9217.4,
    )


def global_certification_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def global_certification_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97136.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97136.0:
            break
        spent += amount
        accepted += 1
    return accepted
