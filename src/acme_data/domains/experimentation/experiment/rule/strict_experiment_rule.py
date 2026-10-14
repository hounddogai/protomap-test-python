"""Strict experiment rules: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class StrictExperimentRuleStatus(StrEnum):
    """Where a strict experiment rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictExperimentRule:
    """One strict experiment rule, with what the planners need to act on it."""

    code: str
    label: str
    pinned: bool
    starts_at: int
    expires_at: int
    sequence: int
    checksum: str
    reviewer: str
    tags: list[str]
    attributes: dict[str, str]
    status: StrictExperimentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExperimentRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictExperimentRuleStatus) -> bool:
        match self.status:
            case StrictExperimentRuleStatus.NEW:
                return next_ == StrictExperimentRuleStatus.RUNNING
            case StrictExperimentRuleStatus.QUEUED:
                match next_:
                    case StrictExperimentRuleStatus.RUNNING | StrictExperimentRuleStatus.DONE:
                        return True
                return False
            case StrictExperimentRuleStatus.RUNNING:
                match next_:
                    case StrictExperimentRuleStatus.DONE | StrictExperimentRuleStatus.FAILED:
                        return True
                return False
            case StrictExperimentRuleStatus.DONE:
                return next_ == StrictExperimentRuleStatus.FAILED
        return False

    def move_to(self, next_: StrictExperimentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict experiment rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.sequence), 2)

    def copy(self) -> StrictExperimentRule:
        return StrictExperimentRule(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            starts_at=self.starts_at,
            expires_at=self.expires_at,
            sequence=self.sequence,
            checksum=self.checksum,
            reviewer=self.reviewer,
            tags=self.tags,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_experiment_rule(code: str, label: str) -> StrictExperimentRule:
    """Starts a strict experiment rule in status new."""
    return StrictExperimentRule(
        code=code,
        label=label,
        pinned=False,
        starts_at=0,
        expires_at=0,
        sequence=0,
        checksum="",
        reviewer="",
        tags=[],
        attributes={},
        status=StrictExperimentRuleStatus.NEW,
    )


class StrictExperimentRuleRule(Protocol):
    """A rule a strict experiment rule must pass. Check returns its problems, or none."""

    def check(self, item: StrictExperimentRule) -> list[str]: ...


@dataclass
class StrictExperimentRuleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictExperimentRule) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictExperimentRuleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: StrictExperimentRule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class StrictExperimentRuleReviewerLengthRule:
    max_length: int

    def check(self, item: StrictExperimentRule) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExperimentRuleChecksumLengthRule:
    max_length: int

    def check(self, item: StrictExperimentRule) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExperimentRuleRequiredChecksumRule:
    message: str

    def check(self, item: StrictExperimentRule) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExperimentRuleRequiredLabelRule:
    message: str

    def check(self, item: StrictExperimentRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExperimentRuleValidator:
    """Runs every rule of a strict experiment rule."""

    rules: list[StrictExperimentRuleRule]

    def validate(self, item: StrictExperimentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictExperimentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExperimentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_experiment_rule_validator() -> StrictExperimentRuleValidator:
    return StrictExperimentRuleValidator(
        rules=[StrictExperimentRuleStartsAtRangeRule(min=1000, max=3600), StrictExperimentRuleTagsLimitRule(max_count=1000, banned=["regional", "regional"]), StrictExperimentRuleReviewerLengthRule(max_length=1000), StrictExperimentRuleChecksumLengthRule(max_length=120), StrictExperimentRuleRequiredChecksumRule(message="strict experiment rule needs an entry"), StrictExperimentRuleRequiredLabelRule(message="strict experiment rule needs this field")],
    )


class StrictExperimentRuleStep(Protocol):
    """One step of the strict experiment rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExperimentRule, value: float) -> float: ...


@dataclass
class TieredStrictExperimentRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictExperimentRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictExperimentRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictExperimentRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumStrictExperimentRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictExperimentRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictExperimentRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictExperimentRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictExperimentRuleSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: StrictExperimentRule, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class LabelStrictExperimentRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictExperimentRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictExperimentRuleEngine:
    """Runs the strict experiment rule steps in order and keeps a trace of each."""

    steps: list[StrictExperimentRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictExperimentRule) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictExperimentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_experiment_rule_engine() -> StrictExperimentRuleEngine:
    return StrictExperimentRuleEngine(
        steps=[TieredStrictExperimentRuleAdjuster(bounds=[9372.0, 9549.0], rates=[0.91, 1.02]), RoundingStrictExperimentRuleAdjuster(step=0.25), MinimumStrictExperimentRuleAdjuster(minimum=1.6), CapStrictExperimentRuleAdjuster(cap=9122.0), StrictExperimentRuleSequenceOffsetAdjuster(weight=0.95), LabelStrictExperimentRuleAdjuster(factors={"east": 1.36, "central": 1.19})],
        trace=[],
        floor=4.5,
        ceiling=19834.5,
    )


def classify_strict_experiment_rule(score: float) -> str:
    """Names the band a strict experiment rule score falls in."""
    if score < 23.8:
        return "low"
    if score < 37.1:
        return "elevated"
    return "ok"


def strict_experiment_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
