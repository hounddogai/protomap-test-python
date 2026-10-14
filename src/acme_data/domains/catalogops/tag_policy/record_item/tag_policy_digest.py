"""Tag policy digests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class TagPolicyDigestStatus(StrEnum):
    """Where a tag policy digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyDigest:
    """One tag policy digest, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    attempts: int
    label: str
    minimum: float
    pinned: bool
    sample_rate: float
    status: TagPolicyDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyDigestStatus) -> bool:
        match self.status:
            case TagPolicyDigestStatus.NEW:
                return next_ == TagPolicyDigestStatus.DONE
            case TagPolicyDigestStatus.QUEUED:
                match next_:
                    case TagPolicyDigestStatus.FAILED:
                        return True
                return False
            case TagPolicyDigestStatus.RUNNING:
                return next_ == TagPolicyDigestStatus.DONE or next_ == TagPolicyDigestStatus.FAILED
            case TagPolicyDigestStatus.DONE:
                match next_:
                    case TagPolicyDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tag policy digest'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.sample_rate * float(self.attempts), 2)

    def copy(self) -> TagPolicyDigest:
        return TagPolicyDigest(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            attempts=self.attempts,
            label=self.label,
            minimum=self.minimum,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_digest(code: str, title: str) -> TagPolicyDigest:
    """Starts a tag policy digest in status new."""
    return TagPolicyDigest(
        code=code,
        title=title,
        maximum=0.0,
        attempts=0,
        label="",
        minimum=0.0,
        pinned=False,
        sample_rate=0.0,
        status=TagPolicyDigestStatus.NEW,
    )


class TagPolicyDigestRule(Protocol):
    """A rule a tag policy digest must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyDigest) -> list[str]: ...


@dataclass
class TagPolicyDigestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyDigest) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyDigestRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyDigestRequiredLabelRule:
    message: str

    def check(self, item: TagPolicyDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyDigestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyDigest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class TagPolicyDigestValidator:
    """Runs every rule of a tag policy digest."""

    rules: list[TagPolicyDigestRule]

    def validate(self, item: TagPolicyDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_digest_validator() -> TagPolicyDigestValidator:
    return TagPolicyDigestValidator(
        rules=[TagPolicyDigestAttemptsRangeRule(min=64, max=3600), TagPolicyDigestRequiredCodeRule(message="tag policy digest needs an entry"), TagPolicyDigestRequiredLabelRule(message="tag policy digest needs an entry"), TagPolicyDigestSampleRateRangeRule(min=2.9, max=2762.0), TagPolicyDigestAllowedCodeRule(allowed=["tiered"])],
    )


class TagPolicyDigestAdjuster(Protocol):
    """One step of the tag policy digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyDigest, value: float) -> float: ...


@dataclass
class TitleTagPolicyDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TagPolicyDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTagPolicyDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TagPolicyDigestAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: TagPolicyDigest, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PercentTagPolicyDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyDigestEngine:
    """Runs the tag policy digest steps in order and keeps a trace of each."""

    steps: list[TagPolicyDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TagPolicyDigest) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tag_policy_digest_engine() -> TagPolicyDigestEngine:
    return TagPolicyDigestEngine(
        steps=[TitleTagPolicyDigestAdjuster(factors={"online": 0.72}), TieredTagPolicyDigestAdjuster(bounds=[4357.0, 4812.0, 7148.0, 9051.0], rates=[0.83, 1.18, 0.94, 0.95]), TagPolicyDigestAttemptsOffsetAdjuster(weight=0.74), PercentTagPolicyDigestAdjuster(percent=18.2)],
        trace=[],
        floor=1.6,
        ceiling=36708.2,
    )


@dataclass
class TagPolicyDigestView:
    """How screens and exports show a tag policy digest."""

    code: str
    title_text: str
    maximum: str
    attempts: str
    label: str
    minimum: str
    pinned: str
    sample_rate_text: str
    status_label: str


def to_tag_policy_digest_view(item: TagPolicyDigest) -> TagPolicyDigestView:
    return TagPolicyDigestView(
        code=truncate(item.code, 80),
        title_text=item.title,
        maximum=format(item.maximum, ".2f"),
        attempts=str(item.attempts),
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        pinned=f"{item.pinned}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_digest_views(items: list[TagPolicyDigest]) -> list[TagPolicyDigestView]:
    views: list[TagPolicyDigestView] = []
    for item in items:
        views.append(to_tag_policy_digest_view(item))
    return views


def sum_tag_policy_digest_view(view: TagPolicyDigestView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_attempts = int(view.attempts)
    parsed_minimum = float(view.minimum)
    return parsed_maximum + float(parsed_attempts) + parsed_minimum


def tag_policy_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24216.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24216.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tag_policy_digest(score: float) -> str:
    """Names the band a tag policy digest score falls in."""
    if score < 4.7:
        return "medium"
    if score < 8.9:
        return "elevated"
    if score < 46.8:
        return "high"
    if score < 95.5:
        return "watch"
    return "critical"
