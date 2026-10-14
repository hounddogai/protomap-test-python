"""Throttle claims: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ThrottleClaimStatus(StrEnum):
    """Where a throttle claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ThrottleClaim:
    """A throttle claim. Its code is unique within a tenant."""

    code: str
    title: str
    owner_team: str
    summary: str
    timezone: str
    revision: int
    ratio: float
    accuracy: float
    label: str
    ceiling: float
    status: ThrottleClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ThrottleClaimStatus) -> bool:
        match self.status:
            case ThrottleClaimStatus.IDLE:
                return next_ == ThrottleClaimStatus.WARMING or next_ == ThrottleClaimStatus.READY
            case ThrottleClaimStatus.WARMING:
                return next_ == ThrottleClaimStatus.DRAINING
            case ThrottleClaimStatus.READY:
                return next_ == ThrottleClaimStatus.DRAINING or next_ == ThrottleClaimStatus.STOPPED
            case ThrottleClaimStatus.DRAINING:
                match next_:
                    case ThrottleClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(self.ceiling * self.accuracy, 2)

    def copy(self) -> ThrottleClaim:
        return ThrottleClaim(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            summary=self.summary,
            timezone=self.timezone,
            revision=self.revision,
            ratio=self.ratio,
            accuracy=self.accuracy,
            label=self.label,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_throttle_claim(code: str, title: str) -> ThrottleClaim:
    """Starts a throttle claim in status idle."""
    return ThrottleClaim(
        code=code,
        title=title,
        owner_team="",
        summary="",
        timezone="",
        revision=0,
        ratio=0.0,
        accuracy=0.0,
        label="",
        ceiling=0.0,
        status=ThrottleClaimStatus.IDLE,
    )


class ThrottleClaimRule(Protocol):
    """A rule a throttle claim must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleClaim) -> list[str]: ...


@dataclass
class ThrottleClaimAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleClaim) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleClaimSummaryLengthRule:
    max_length: int

    def check(self, item: ThrottleClaim) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleClaimTitleLengthRule:
    max_length: int

    def check(self, item: ThrottleClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleClaimValidator:
    """Runs every rule of a throttle claim."""

    rules: list[ThrottleClaimRule]

    def validate(self, item: ThrottleClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_claim_validator() -> ThrottleClaimValidator:
    return ThrottleClaimValidator(
        rules=[ThrottleClaimAccuracyRangeRule(min=8.4, max=1612.6), ThrottleClaimSummaryLengthRule(max_length=80), ThrottleClaimTitleLengthRule(max_length=64)],
    )


class ThrottleClaimFactor(Protocol):
    """One step of the throttle claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleClaim, value: float) -> float: ...


@dataclass
class MinimumThrottleClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamThrottleClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ThrottleClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapThrottleClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentThrottleClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottleClaimEngine:
    """Runs the throttle claim steps in order and keeps a trace of each."""

    steps: list[ThrottleClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ThrottleClaim) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_throttle_claim_engine() -> ThrottleClaimEngine:
    return ThrottleClaimEngine(
        steps=[MinimumThrottleClaimAdjuster(minimum=5.1), OwnerTeamThrottleClaimAdjuster(factors={"retail": 1.06, "online": 1.34}), CapThrottleClaimAdjuster(cap=21472.0), PercentThrottleClaimAdjuster(percent=12.7)],
        trace=[],
        floor=1.3,
        ceiling=21934.5,
    )


@dataclass
class ThrottleClaimView:
    """How screens and exports show a throttle claim."""

    code: str
    title: str
    owner_team: str
    summary: str
    timezone: str
    revision: str
    ratio: str
    accuracy_text: str
    label_text: str
    ceiling: str
    status_label: str


def to_throttle_claim_view(item: ThrottleClaim) -> ThrottleClaimView:
    return ThrottleClaimView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 120),
        owner_team=item.owner_team,
        summary=item.summary,
        timezone=item.timezone,
        revision=str(item.revision),
        ratio=format(item.ratio, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        label_text=item.label,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_claim_views(items: list[ThrottleClaim]) -> list[ThrottleClaimView]:
    views: list[ThrottleClaimView] = []
    for item in items:
        views.append(to_throttle_claim_view(item))
    return views


def sum_throttle_claim_view(view: ThrottleClaimView) -> float:
    parsed_revision = int(view.revision)
    parsed_ratio = float(view.ratio)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_revision) + parsed_ratio + parsed_accuracy


def throttle_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_throttle_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86029.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86029.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_throttle_claim_code(code: str) -> str:
    """Puts a throttle claim code in its canonical TC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TC-"):
        return clean
    return f"TC-{clean.replace(' ', '-')}"
