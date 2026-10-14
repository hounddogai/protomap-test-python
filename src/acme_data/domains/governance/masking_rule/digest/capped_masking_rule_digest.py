"""Capped masking rule digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedMaskingRuleDigestStatus(StrEnum):
    """Where a capped masking rule digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedMaskingRuleDigest:
    """One capped masking rule digest, with what the planners need to act on it."""

    code: str
    title: str
    rate: float
    ends_at: int
    owner_team: str
    drift: float
    status: CappedMaskingRuleDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMaskingRuleDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedMaskingRuleDigestStatus) -> bool:
        match self.status:
            case CappedMaskingRuleDigestStatus.PROPOSED:
                match next_:
                    case CappedMaskingRuleDigestStatus.APPROVED | CappedMaskingRuleDigestStatus.REJECTED:
                        return True
                return False
            case CappedMaskingRuleDigestStatus.APPROVED:
                match next_:
                    case CappedMaskingRuleDigestStatus.REJECTED | CappedMaskingRuleDigestStatus.WITHDRAWN:
                        return True
                return False
            case CappedMaskingRuleDigestStatus.REJECTED:
                return next_ == CappedMaskingRuleDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedMaskingRuleDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped masking rule digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) + self.drift, 2)

    def copy(self) -> CappedMaskingRuleDigest:
        return CappedMaskingRuleDigest(
            code=self.code,
            title=self.title,
            rate=self.rate,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_masking_rule_digest(code: str, title: str) -> CappedMaskingRuleDigest:
    """Starts a capped masking rule digest in status proposed."""
    return CappedMaskingRuleDigest(
        code=code,
        title=title,
        rate=0.0,
        ends_at=0,
        owner_team="",
        drift=0.0,
        status=CappedMaskingRuleDigestStatus.PROPOSED,
    )


class CappedMaskingRuleDigestRule(Protocol):
    """A rule a capped masking rule digest must pass. Check returns its problems, or none."""

    def check(self, item: CappedMaskingRuleDigest) -> list[str]: ...


@dataclass
class CappedMaskingRuleDigestRequiredCodeRule:
    message: str

    def check(self, item: CappedMaskingRuleDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMaskingRuleDigestDriftRangeRule:
    min: float
    max: float

    def check(self, item: CappedMaskingRuleDigest) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class CappedMaskingRuleDigestTitleLengthRule:
    max_length: int

    def check(self, item: CappedMaskingRuleDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMaskingRuleDigestValidator:
    """Runs every rule of a capped masking rule digest."""

    rules: list[CappedMaskingRuleDigestRule]

    def validate(self, item: CappedMaskingRuleDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMaskingRuleDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMaskingRuleDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_masking_rule_digest_validator() -> CappedMaskingRuleDigestValidator:
    return CappedMaskingRuleDigestValidator(
        rules=[CappedMaskingRuleDigestRequiredCodeRule(message="capped masking rule digest needs this field"), CappedMaskingRuleDigestDriftRangeRule(min=5.3, max=221.7), CappedMaskingRuleDigestTitleLengthRule(max_length=120)],
    )


class CappedMaskingRuleDigestFactor(Protocol):
    """One step of the capped masking rule digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMaskingRuleDigest, value: float) -> float: ...


@dataclass
class TieredCappedMaskingRuleDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedMaskingRuleDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCappedMaskingRuleDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedMaskingRuleDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedMaskingRuleDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedMaskingRuleDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedMaskingRuleDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedMaskingRuleDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedMaskingRuleDigestEngine:
    """Runs the capped masking rule digest steps in order and keeps a trace of each."""

    steps: list[CappedMaskingRuleDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedMaskingRuleDigest) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedMaskingRuleDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_masking_rule_digest_engine(flags: Registry) -> CappedMaskingRuleDigestEngine:
    return CappedMaskingRuleDigestEngine(
        steps=[TieredCappedMaskingRuleDigestAdjuster(bounds=[5190.0, 5898.0, 7714.0], rates=[0.81, 1.09, 0.93]), CapCappedMaskingRuleDigestAdjuster(cap=12226.0), FlaggedCappedMaskingRuleDigestAdjuster(flags=flags, flag="capped-masking-rule-digest-batched", percent=-6.1), RoundingCappedMaskingRuleDigestAdjuster(step=1.0)],
        trace=[],
        floor=1.7,
        ceiling=70069.9,
    )


def capped_masking_rule_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27069.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27069.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_masking_rule_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
