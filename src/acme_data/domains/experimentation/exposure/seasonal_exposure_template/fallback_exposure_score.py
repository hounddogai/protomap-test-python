"""Fallback exposure scores: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackExposureScoreStatus(StrEnum):
    """Where a fallback exposure score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackExposureScore:
    """The record of a fallback exposure score and its current status."""

    code: str
    name: str
    retries: int
    archived: bool
    limit: int
    status: FallbackExposureScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExposureScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackExposureScoreStatus) -> bool:
        match self.status:
            case FallbackExposureScoreStatus.IDLE:
                return next_ == FallbackExposureScoreStatus.STOPPED
            case FallbackExposureScoreStatus.WARMING:
                return next_ == FallbackExposureScoreStatus.DRAINING
            case FallbackExposureScoreStatus.READY:
                match next_:
                    case FallbackExposureScoreStatus.STOPPED:
                        return True
                return False
            case FallbackExposureScoreStatus.DRAINING:
                return next_ == FallbackExposureScoreStatus.STOPPED
        return False

    def move_to(self, next_: FallbackExposureScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback exposure score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback exposure score'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.limit) + float(self.retries), 2)

    def copy(self) -> FallbackExposureScore:
        return FallbackExposureScore(
            code=self.code,
            name=self.name,
            retries=self.retries,
            archived=self.archived,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_exposure_score(code: str, name: str) -> FallbackExposureScore:
    """Starts a fallback exposure score in status idle."""
    return FallbackExposureScore(
        code=code,
        name=name,
        retries=0,
        archived=False,
        limit=0,
        status=FallbackExposureScoreStatus.IDLE,
    )


class FallbackExposureScoreRule(Protocol):
    """A rule a fallback exposure score must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExposureScore) -> list[str]: ...


@dataclass
class FallbackExposureScoreNameLengthRule:
    max_length: int

    def check(self, item: FallbackExposureScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExposureScoreArchivedGuardRule:
    limit: int

    def check(self, item: FallbackExposureScore) -> list[str]:
        if item.archived and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while archived"]
        return []


@dataclass
class FallbackExposureScoreCodePrefixRule:
    prefix: str

    def check(self, item: FallbackExposureScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackExposureScoreRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExposureScore) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FallbackExposureScoreCodeLengthRule:
    max_length: int

    def check(self, item: FallbackExposureScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExposureScoreValidator:
    """Runs every rule of a fallback exposure score."""

    rules: list[FallbackExposureScoreRule]

    def validate(self, item: FallbackExposureScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackExposureScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExposureScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_exposure_score_validator() -> FallbackExposureScoreValidator:
    return FallbackExposureScoreValidator(
        rules=[FallbackExposureScoreNameLengthRule(max_length=255), FallbackExposureScoreArchivedGuardRule(limit=16), FallbackExposureScoreCodePrefixRule(prefix="REF"), FallbackExposureScoreRetriesRangeRule(min=255, max=86400), FallbackExposureScoreCodeLengthRule(max_length=1000)],
    )


class FallbackExposureScoreModifier(Protocol):
    """One step of the fallback exposure score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExposureScore, value: float) -> float: ...


@dataclass
class FlaggedFallbackExposureScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackExposureScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackExposureScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExposureScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackExposureScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackExposureScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackExposureScoreEngine:
    """Runs the fallback exposure score steps in order and keeps a trace of each."""

    steps: list[FallbackExposureScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackExposureScore) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[FallbackExposureScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_exposure_score_engine(flags: Registry) -> FallbackExposureScoreEngine:
    return FallbackExposureScoreEngine(
        steps=[FlaggedFallbackExposureScoreAdjuster(flags=flags, flag="fallback-exposure-score-lenient", percent=-5.0), CapFallbackExposureScoreAdjuster(cap=38674.0), RoundingFallbackExposureScoreAdjuster(step=5.0)],
        trace=[],
        floor=3.3,
        ceiling=65980.5,
    )


def classify_fallback_exposure_score(score: float) -> str:
    """Names the band a fallback exposure score score falls in."""
    if score < 30.7:
        return "medium"
    if score < 46.0:
        return "low"
    return "elevated"


def merge_fallback_exposure_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_exposure_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def fallback_exposure_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78266.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78266.0:
            break
        spent += amount
        accepted += 1
    return accepted
