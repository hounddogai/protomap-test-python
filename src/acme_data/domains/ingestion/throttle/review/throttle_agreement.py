"""Throttle agreements: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleAgreementStatus(StrEnum):
    """Where a throttle agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ThrottleAgreement:
    """A throttle agreement. Its code is unique within a tenant."""

    code: str
    name: str
    timezone: str
    notes: str
    window_days: int
    label: str
    tags: list[str]
    status: ThrottleAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ThrottleAgreementStatus) -> bool:
        match self.status:
            case ThrottleAgreementStatus.PLANNED:
                return next_ == ThrottleAgreementStatus.IN_PROGRESS or next_ == ThrottleAgreementStatus.CANCELLED
            case ThrottleAgreementStatus.SCHEDULED:
                match next_:
                    case ThrottleAgreementStatus.IN_PROGRESS | ThrottleAgreementStatus.COMPLETED:
                        return True
                return False
            case ThrottleAgreementStatus.IN_PROGRESS:
                match next_:
                    case ThrottleAgreementStatus.COMPLETED | ThrottleAgreementStatus.CANCELLED:
                        return True
                return False
            case ThrottleAgreementStatus.COMPLETED:
                return next_ == ThrottleAgreementStatus.CANCELLED
        return False

    def move_to(self, next_: ThrottleAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'throttle agreement'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ThrottleAgreement:
        return ThrottleAgreement(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            notes=self.notes,
            window_days=self.window_days,
            label=self.label,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_throttle_agreement(code: str, name: str) -> ThrottleAgreement:
    """Starts a throttle agreement in status planned."""
    return ThrottleAgreement(
        code=code,
        name=name,
        timezone="",
        notes="",
        window_days=0,
        label="",
        tags=[],
        status=ThrottleAgreementStatus.PLANNED,
    )


class ThrottleAgreementRule(Protocol):
    """A rule a throttle agreement must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleAgreement) -> list[str]: ...


@dataclass
class ThrottleAgreementTimezoneLengthRule:
    max_length: int

    def check(self, item: ThrottleAgreement) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleAgreementRequiredNameRule:
    message: str

    def check(self, item: ThrottleAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleAgreementAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ThrottleAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is not allowed"]
        return []


@dataclass
class ThrottleAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleAgreementValidator:
    """Runs every rule of a throttle agreement."""

    rules: list[ThrottleAgreementRule]

    def validate(self, item: ThrottleAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_agreement_validator() -> ThrottleAgreementValidator:
    return ThrottleAgreementValidator(
        rules=[ThrottleAgreementTimezoneLengthRule(max_length=120), ThrottleAgreementRequiredNameRule(message="throttle agreement needs an entry"), ThrottleAgreementAllowedTimezoneRule(allowed=["fallback", "regional", "capped"]), ThrottleAgreementCodePrefixRule(prefix="REF")],
    )


class ThrottleAgreementFactor(Protocol):
    """One step of the throttle agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleAgreement, value: float) -> float: ...


@dataclass
class ThrottleAgreementWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ThrottleAgreement, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CapThrottleAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedThrottleAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottleAgreementEngine:
    """Runs the throttle agreement steps in order and keeps a trace of each."""

    steps: list[ThrottleAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ThrottleAgreement) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_throttle_agreement_engine(flags: Registry) -> ThrottleAgreementEngine:
    return ThrottleAgreementEngine(
        steps=[ThrottleAgreementWindowDaysOffsetAdjuster(weight=1.42), CapThrottleAgreementAdjuster(cap=13917.0), FlaggedThrottleAgreementAdjuster(flags=flags, flag="throttle-agreement-lenient", percent=-1.3)],
        trace=[],
        floor=3.7,
        ceiling=30661.3,
    )


@dataclass
class ThrottleAgreementReport:
    """Totals of throttle agreements by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_throttle_agreement_report(
    title: str,
    items: list[ThrottleAgreement],
    clock: Clock,
) -> ThrottleAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ThrottleAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_throttle_agreement_code(code: str) -> str:
    """Puts a throttle agreement code in its canonical TA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TA-"):
        return clean
    return f"TA-{clean.replace(' ', '-')}"


def probe_throttle_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
