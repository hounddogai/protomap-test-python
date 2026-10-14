"""Exposure claims: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureClaimStatus(StrEnum):
    """Where a exposure claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureClaim:
    """A exposure claim as the exposure team keeps it."""

    code: str
    label: str
    batch_size: int
    capacity: int
    revision: int
    maximum: float
    currency: str
    title: str
    channel: str
    contact_email: str
    version: int
    status: ExposureClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureClaimStatus) -> bool:
        match self.status:
            case ExposureClaimStatus.NEW:
                return next_ == ExposureClaimStatus.DONE or next_ == ExposureClaimStatus.FAILED
            case ExposureClaimStatus.QUEUED:
                return next_ == ExposureClaimStatus.FAILED
            case ExposureClaimStatus.RUNNING:
                match next_:
                    case ExposureClaimStatus.FAILED:
                        return True
                return False
            case ExposureClaimStatus.DONE:
                match next_:
                    case ExposureClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'exposure claim'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.version) * float(self.capacity), 2)

    def copy(self) -> ExposureClaim:
        return ExposureClaim(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            capacity=self.capacity,
            revision=self.revision,
            maximum=self.maximum,
            currency=self.currency,
            title=self.title,
            channel=self.channel,
            contact_email=self.contact_email,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_exposure_claim(code: str, label: str) -> ExposureClaim:
    """Starts a exposure claim in status new."""
    return ExposureClaim(
        code=code,
        label=label,
        batch_size=0,
        capacity=0,
        revision=0,
        maximum=0.0,
        currency="",
        title="",
        channel="",
        contact_email="",
        version=0,
        status=ExposureClaimStatus.NEW,
    )


class ExposureClaimRule(Protocol):
    """A rule a exposure claim must pass. Check returns its problems, or none."""

    def check(self, item: ExposureClaim) -> list[str]: ...


@dataclass
class ExposureClaimAllowedChannelRule:
    allowed: list[str]

    def check(self, item: ExposureClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class ExposureClaimLabelLengthRule:
    max_length: int

    def check(self, item: ExposureClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureClaimCodePrefixRule:
    prefix: str

    def check(self, item: ExposureClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ExposureClaim) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ExposureClaimRequiredTitleRule:
    message: str

    def check(self, item: ExposureClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureClaimRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ExposureClaim) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureClaimValidator:
    """Runs every rule of a exposure claim."""

    rules: list[ExposureClaimRule]

    def validate(self, item: ExposureClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_claim_validator() -> ExposureClaimValidator:
    return ExposureClaimValidator(
        rules=[ExposureClaimAllowedChannelRule(allowed=["regional", "strict", "tiered"]), ExposureClaimLabelLengthRule(max_length=16), ExposureClaimCodePrefixRule(prefix="ACM"), ExposureClaimCapacityRangeRule(min=120, max=86400), ExposureClaimRequiredTitleRule(message="exposure claim needs a value"), ExposureClaimRevisionRangeRule(min=32, max=64)],
    )


class ExposureClaimModifier(Protocol):
    """One step of the exposure claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureClaim, value: float) -> float: ...


@dataclass
class RoundingExposureClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentExposureClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExposureClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelExposureClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ExposureClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExposureClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExposureClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExposureClaimEngine:
    """Runs the exposure claim steps in order and keeps a trace of each."""

    steps: list[ExposureClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExposureClaim) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_exposure_claim_engine(flags: Registry) -> ExposureClaimEngine:
    return ExposureClaimEngine(
        steps=[RoundingExposureClaimAdjuster(step=5.0), PercentExposureClaimAdjuster(percent=-8.8), MinimumExposureClaimAdjuster(minimum=36.7), ChannelExposureClaimAdjuster(factors={"north": 0.88}), FlaggedExposureClaimAdjuster(flags=flags, flag="exposure-claim-weighted", percent=-2.6), CapExposureClaimAdjuster(cap=19137.0)],
        trace=[],
        floor=0.0,
        ceiling=52707.4,
    )


@dataclass
class ExposureClaimReport:
    """Totals of exposure claims by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_exposure_claim_report(title: str, items: list[ExposureClaim], clock: Clock) -> ExposureClaimReport:
    groups: dict[str, list[ExposureClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ExposureClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def exposure_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_exposure_claim(score: float) -> str:
    """Names the band a exposure claim score falls in."""
    if score < 21.3:
        return "high"
    if score < 40.3:
        return "elevated"
    if score < 42.4:
        return "critical"
    return "minimal"
