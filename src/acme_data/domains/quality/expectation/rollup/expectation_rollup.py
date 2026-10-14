"""Expectation rollups: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.schedule.check_run_override import normalize_check_run_override_code
from acme_data.domains.quality.check_run.schedule.check_run_schedule import CheckRunSchedule
from acme_data.domains.quality.profile.schedule.profile_entry import normalize_profile_entry_code
from acme_data.domains.quality.profile.schedule.profile_schedule import ProfileSchedule
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExpectationRollupStatus(StrEnum):
    """Where a expectation rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExpectationRollup:
    """One expectation rollup, with what the planners need to act on it."""

    code: str
    label: str
    null_ratio: float
    row_count: int
    channel: str
    maximum: float
    attempts: int
    job_id: str
    limit: int
    status: ExpectationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExpectationRollupStatus) -> bool:
        match self.status:
            case ExpectationRollupStatus.IDLE:
                match next_:
                    case ExpectationRollupStatus.DRAINING:
                        return True
                return False
            case ExpectationRollupStatus.WARMING:
                return next_ == ExpectationRollupStatus.READY or next_ == ExpectationRollupStatus.DRAINING
            case ExpectationRollupStatus.READY:
                match next_:
                    case ExpectationRollupStatus.DRAINING:
                        return True
                return False
            case ExpectationRollupStatus.DRAINING:
                match next_:
                    case ExpectationRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.row_count) * self.null_ratio, 2)

    def copy(self) -> ExpectationRollup:
        return ExpectationRollup(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            row_count=self.row_count,
            channel=self.channel,
            maximum=self.maximum,
            attempts=self.attempts,
            job_id=self.job_id,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_expectation_rollup(code: str, label: str) -> ExpectationRollup:
    """Starts a expectation rollup in status idle."""
    return ExpectationRollup(
        code=code,
        label=label,
        null_ratio=0.0,
        row_count=0,
        channel="",
        maximum=0.0,
        attempts=0,
        job_id="",
        limit=0,
        status=ExpectationRollupStatus.IDLE,
    )


class ExpectationRollupRule(Protocol):
    """A rule a expectation rollup must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationRollup) -> list[str]: ...


@dataclass
class ExpectationRollupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationRollup) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ExpectationRollupJobIdLengthRule:
    max_length: int

    def check(self, item: ExpectationRollup) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationRollupChannelLengthRule:
    max_length: int

    def check(self, item: ExpectationRollup) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationRollupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ExpectationRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class ExpectationRollupRequiredChannelRule:
    message: str

    def check(self, item: ExpectationRollup) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationRollupRequiredLabelRule:
    message: str

    def check(self, item: ExpectationRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationRollupValidator:
    """Runs every rule of a expectation rollup."""

    rules: list[ExpectationRollupRule]

    def validate(self, item: ExpectationRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_rollup_validator() -> ExpectationRollupValidator:
    return ExpectationRollupValidator(
        rules=[ExpectationRollupRowCountRangeRule(min=32, max=120), ExpectationRollupJobIdLengthRule(max_length=32), ExpectationRollupChannelLengthRule(max_length=1000), ExpectationRollupAllowedLabelRule(allowed=["regional", "default"]), ExpectationRollupRequiredChannelRule(message="expectation rollup needs this field"), ExpectationRollupRequiredLabelRule(message="expectation rollup needs this field")],
    )


class ExpectationRollupModifier(Protocol):
    """One step of the expectation rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationRollup, value: float) -> float: ...


@dataclass
class TieredExpectationRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExpectationRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentExpectationRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelExpectationRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ExpectationRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExpectationRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExpectationRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationRollupEngine:
    """Runs the expectation rollup steps in order and keeps a trace of each."""

    steps: list[ExpectationRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationRollup) -> float:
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

    def evaluate_all(self, items: list[ExpectationRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_rollup_engine(flags: Registry) -> ExpectationRollupEngine:
    return ExpectationRollupEngine(
        steps=[TieredExpectationRollupAdjuster(bounds=[2954.0, 7989.0, 9488.0, 9594.0], rates=[0.83, 1.19, 0.97, 0.89]), MinimumExpectationRollupAdjuster(minimum=34.2), PercentExpectationRollupAdjuster(percent=-0.7), ChannelExpectationRollupAdjuster(factors={"west": 1.07}), FlaggedExpectationRollupAdjuster(flags=flags, flag="expectation-rollup-strict", percent=-8.4), CapExpectationRollupAdjuster(cap=9551.0)],
        trace=[],
        floor=1.7,
        ceiling=26203.9,
    )


@dataclass
class ExpectationRollupView:
    """How screens and exports show a expectation rollup."""

    code_text: str
    label_text: str
    null_ratio: str
    row_count_text: str
    channel_text: str
    maximum: str
    attempts: str
    job_id_text: str
    limit: str
    status_label: str


def to_expectation_rollup_view(item: ExpectationRollup) -> ExpectationRollupView:
    return ExpectationRollupView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        row_count_text=str(item.row_count),
        channel_text=truncate(item.channel, 40),
        maximum=format(item.maximum, ".2f"),
        attempts=str(item.attempts),
        job_id_text=item.job_id,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_rollup_views(items: list[ExpectationRollup]) -> list[ExpectationRollupView]:
    views: list[ExpectationRollupView] = []
    for item in items:
        views.append(to_expectation_rollup_view(item))
    return views


def sum_expectation_rollup_view(view: ExpectationRollupView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_row_count = int(view.row_count_text)
    parsed_maximum = float(view.maximum)
    return parsed_null_ratio + float(parsed_row_count) + parsed_maximum


def expectation_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35494.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35494.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_expectation_rollup(score: float) -> str:
    """Names the band a expectation rollup score falls in."""
    if score < 36.5:
        return "critical"
    if score < 83.3:
        return "watch"
    if score < 88.4:
        return "elevated"
    return "minimal"


def probe_expectation_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_profile_schedules_for_rollup(items: list[ProfileSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_expectation_rollups_from_schedule(items: list[ProfileSchedule]) -> list[ExpectationRollup]:
    out: list[ExpectationRollup] = []
    for item in items:
        derived = new_expectation_rollup(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_expectation_rollup(item: ExpectationRollup) -> str:
    return normalize_profile_entry_code(item.code)


def summarize_check_run_schedules_for_rollup(items: list[CheckRunSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_expectation_rollups_from_schedule_extra(items: list[CheckRunSchedule]) -> list[ExpectationRollup]:
    out: list[ExpectationRollup] = []
    for item in items:
        derived = new_expectation_rollup(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_expectation_rollup_extra(item: ExpectationRollup) -> str:
    return normalize_check_run_override_code(item.code)
