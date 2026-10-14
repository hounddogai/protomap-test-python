"""Manual cursor digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualCursorDigestStatus(StrEnum):
    """Where a manual cursor digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualCursorDigest:
    """A manual cursor digest. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    tags: list[str]
    rate: float
    status: ManualCursorDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCursorDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualCursorDigestStatus) -> bool:
        match self.status:
            case ManualCursorDigestStatus.IDLE:
                match next_:
                    case ManualCursorDigestStatus.DRAINING:
                        return True
                return False
            case ManualCursorDigestStatus.WARMING:
                match next_:
                    case ManualCursorDigestStatus.READY:
                        return True
                return False
            case ManualCursorDigestStatus.READY:
                match next_:
                    case ManualCursorDigestStatus.DRAINING:
                        return True
                return False
            case ManualCursorDigestStatus.DRAINING:
                return next_ == ManualCursorDigestStatus.STOPPED
        return False

    def move_to(self, next_: ManualCursorDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cursor digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual cursor digest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(self.rate + self.score, 2)

    def copy(self) -> ManualCursorDigest:
        return ManualCursorDigest(
            code=self.code,
            title=self.title,
            score=self.score,
            tags=self.tags,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_cursor_digest(code: str, title: str) -> ManualCursorDigest:
    """Starts a manual cursor digest in status idle."""
    return ManualCursorDigest(
        code=code,
        title=title,
        score=0.0,
        tags=[],
        rate=0.0,
        status=ManualCursorDigestStatus.IDLE,
    )


class ManualCursorDigestRule(Protocol):
    """A rule a manual cursor digest must pass. Check returns its problems, or none."""

    def check(self, item: ManualCursorDigest) -> list[str]: ...


@dataclass
class ManualCursorDigestTitleLengthRule:
    max_length: int

    def check(self, item: ManualCursorDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCursorDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualCursorDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ManualCursorDigestRequiredTitleRule:
    message: str

    def check(self, item: ManualCursorDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorDigestRequiredCodeRule:
    message: str

    def check(self, item: ManualCursorDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorDigestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualCursorDigest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualCursorDigestScoreRangeRule:
    min: float
    max: float

    def check(self, item: ManualCursorDigest) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ManualCursorDigestValidator:
    """Runs every rule of a manual cursor digest."""

    rules: list[ManualCursorDigestRule]

    def validate(self, item: ManualCursorDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualCursorDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCursorDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cursor_digest_validator() -> ManualCursorDigestValidator:
    return ManualCursorDigestValidator(
        rules=[ManualCursorDigestTitleLengthRule(max_length=1000), ManualCursorDigestAllowedCodeRule(allowed=["strict", "scheduled"]), ManualCursorDigestRequiredTitleRule(message="manual cursor digest needs an entry"), ManualCursorDigestRequiredCodeRule(message="manual cursor digest needs a value"), ManualCursorDigestTagsLimitRule(max_count=16, banned=["lenient", "tiered"]), ManualCursorDigestScoreRangeRule(min=4.2, max=3427.0)],
    )


class ManualCursorDigestStep(Protocol):
    """One step of the manual cursor digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCursorDigest, value: float) -> float: ...


@dataclass
class TitleManualCursorDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualCursorDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualCursorDigestRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ManualCursorDigest, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedManualCursorDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualCursorDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualCursorDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCursorDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualCursorDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCursorDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualCursorDigestEngine:
    """Runs the manual cursor digest steps in order and keeps a trace of each."""

    steps: list[ManualCursorDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualCursorDigest) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ManualCursorDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_cursor_digest_engine(flags: Registry) -> ManualCursorDigestEngine:
    return ManualCursorDigestEngine(
        steps=[TitleManualCursorDigestAdjuster(factors={"south": 0.92, "central": 1.24, "west": 1.35}), ManualCursorDigestRateOffsetAdjuster(weight=0.83), FlaggedManualCursorDigestAdjuster(flags=flags, flag="manual-cursor-digest-weighted", percent=-0.6), MinimumManualCursorDigestAdjuster(minimum=39.9), RoundingManualCursorDigestAdjuster(step=0.05)],
        trace=[],
        floor=2.8,
        ceiling=38336.3,
    )


def manual_cursor_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93435.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93435.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_cursor_digest_code(code: str) -> str:
    """Puts a manual cursor digest code in its canonical MCD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCD-"):
        return clean
    return f"MCD-{clean.replace(' ', '-')}"
