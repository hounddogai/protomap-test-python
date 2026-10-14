"""Legacy check run baselines: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class LegacyCheckRunBaselineStatus(StrEnum):
    """Where a legacy check run baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyCheckRunBaseline:
    """A legacy check run baseline as the check run team keeps it."""

    code: str
    label: str
    sample_rate: float
    locale: str
    region: str
    null_ratio: float
    status: LegacyCheckRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCheckRunBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyCheckRunBaselineStatus) -> bool:
        match self.status:
            case LegacyCheckRunBaselineStatus.IDLE:
                match next_:
                    case LegacyCheckRunBaselineStatus.WARMING | LegacyCheckRunBaselineStatus.STOPPED:
                        return True
                return False
            case LegacyCheckRunBaselineStatus.WARMING:
                match next_:
                    case LegacyCheckRunBaselineStatus.READY | LegacyCheckRunBaselineStatus.STOPPED:
                        return True
                return False
            case LegacyCheckRunBaselineStatus.READY:
                return next_ == LegacyCheckRunBaselineStatus.STOPPED
            case LegacyCheckRunBaselineStatus.DRAINING:
                return next_ == LegacyCheckRunBaselineStatus.STOPPED
        return False

    def move_to(self, next_: LegacyCheckRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy check run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(self.sample_rate - self.null_ratio, 2)

    def copy(self) -> LegacyCheckRunBaseline:
        return LegacyCheckRunBaseline(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            locale=self.locale,
            region=self.region,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_check_run_baseline(code: str, label: str) -> LegacyCheckRunBaseline:
    """Starts a legacy check run baseline in status idle."""
    return LegacyCheckRunBaseline(
        code=code,
        label=label,
        sample_rate=0.0,
        locale="",
        region="",
        null_ratio=0.0,
        status=LegacyCheckRunBaselineStatus.IDLE,
    )


class LegacyCheckRunBaselineRule(Protocol):
    """A rule a legacy check run baseline must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCheckRunBaseline) -> list[str]: ...


@dataclass
class LegacyCheckRunBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyCheckRunBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class LegacyCheckRunBaselineRequiredLocaleRule:
    message: str

    def check(self, item: LegacyCheckRunBaseline) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunBaselineNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCheckRunBaseline) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCheckRunBaselineRegionLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunBaseline) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunBaselineValidator:
    """Runs every rule of a legacy check run baseline."""

    rules: list[LegacyCheckRunBaselineRule]

    def validate(self, item: LegacyCheckRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCheckRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCheckRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_check_run_baseline_validator() -> LegacyCheckRunBaselineValidator:
    return LegacyCheckRunBaselineValidator(
        rules=[LegacyCheckRunBaselineAllowedCodeRule(allowed=[]), LegacyCheckRunBaselineRequiredLocaleRule(message="legacy check run baseline needs a value"), LegacyCheckRunBaselineNullRatioRangeRule(min=3.1, max=4234.2), LegacyCheckRunBaselineRegionLengthRule(max_length=80)],
    )


class LegacyCheckRunBaselineStep(Protocol):
    """One step of the legacy check run baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCheckRunBaseline, value: float) -> float: ...


@dataclass
class LegacyCheckRunBaselineSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: LegacyCheckRunBaseline, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumLegacyCheckRunBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCheckRunBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyCheckRunBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCheckRunBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyCheckRunBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCheckRunBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyCheckRunBaselineEngine:
    """Runs the legacy check run baseline steps in order and keeps a trace of each."""

    steps: list[LegacyCheckRunBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyCheckRunBaseline) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCheckRunBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_check_run_baseline_engine(flags: Registry) -> LegacyCheckRunBaselineEngine:
    return LegacyCheckRunBaselineEngine(
        steps=[LegacyCheckRunBaselineSampleRateOffsetAdjuster(weight=1.97), MinimumLegacyCheckRunBaselineAdjuster(minimum=2.8), FlaggedLegacyCheckRunBaselineAdjuster(flags=flags, flag="legacy-check-run-baseline-legacy", percent=-3.7), PercentLegacyCheckRunBaselineAdjuster(percent=-21.9)],
        trace=[],
        floor=4.6,
        ceiling=81203.2,
    )


def normalize_legacy_check_run_baseline_code(code: str) -> str:
    """Puts a legacy check run baseline code in its canonical LCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRB-"):
        return clean
    return f"LCRB-{clean.replace(' ', '-')}"


def legacy_check_run_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70428.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70428.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_check_run_baseline(score: float) -> str:
    """Names the band a legacy check run baseline score falls in."""
    if score < 30.4:
        return "high"
    if score < 71.8:
        return "elevated"
    if score < 96.0:
        return "watch"
    if score < 98.3:
        return "medium"
    return "critical"
