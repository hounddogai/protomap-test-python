"""Lenient topic adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LenientTopicAdjustmentStatus(StrEnum):
    """Where a lenient topic adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientTopicAdjustment:
    """The record of a lenient topic adjustment and its current status."""

    code: str
    title: str
    accuracy: float
    contact_email: str
    amount: float
    checksum: str
    grace_days: int
    version: int
    channel: str
    batch_size: int
    status: LenientTopicAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientTopicAdjustmentStatus) -> bool:
        match self.status:
            case LenientTopicAdjustmentStatus.DRAFT:
                match next_:
                    case LenientTopicAdjustmentStatus.ACTIVE | LenientTopicAdjustmentStatus.CLOSED:
                        return True
                return False
            case LenientTopicAdjustmentStatus.PENDING:
                return next_ == LenientTopicAdjustmentStatus.SUSPENDED
            case LenientTopicAdjustmentStatus.ACTIVE:
                match next_:
                    case LenientTopicAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case LenientTopicAdjustmentStatus.SUSPENDED:
                match next_:
                    case LenientTopicAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTopicAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'lenient topic adjustment'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.grace_days) - self.accuracy, 2)

    def copy(self) -> LenientTopicAdjustment:
        return LenientTopicAdjustment(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            contact_email=self.contact_email,
            amount=self.amount,
            checksum=self.checksum,
            grace_days=self.grace_days,
            version=self.version,
            channel=self.channel,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_topic_adjustment(code: str, title: str) -> LenientTopicAdjustment:
    """Starts a lenient topic adjustment in status draft."""
    return LenientTopicAdjustment(
        code=code,
        title=title,
        accuracy=0.0,
        contact_email="",
        amount=0.0,
        checksum="",
        grace_days=0,
        version=0,
        channel="",
        batch_size=0,
        status=LenientTopicAdjustmentStatus.DRAFT,
    )


class LenientTopicAdjustmentRule(Protocol):
    """A rule a lenient topic adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicAdjustment) -> list[str]: ...


@dataclass
class LenientTopicAdjustmentRequiredContactEmailRule:
    message: str

    def check(self, item: LenientTopicAdjustment) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientTopicAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicAdjustmentVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientTopicAdjustment) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class LenientTopicAdjustmentChecksumLengthRule:
    max_length: int

    def check(self, item: LenientTopicAdjustment) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: LenientTopicAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicAdjustmentValidator:
    """Runs every rule of a lenient topic adjustment."""

    rules: list[LenientTopicAdjustmentRule]

    def validate(self, item: LenientTopicAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTopicAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_adjustment_validator() -> LenientTopicAdjustmentValidator:
    return LenientTopicAdjustmentValidator(
        rules=[LenientTopicAdjustmentRequiredContactEmailRule(message="lenient topic adjustment needs this field"), LenientTopicAdjustmentCodeLengthRule(max_length=1000), LenientTopicAdjustmentVersionRangeRule(min=16, max=86400), LenientTopicAdjustmentChecksumLengthRule(max_length=32), LenientTopicAdjustmentRequiredCodeRule(message="lenient topic adjustment needs a value")],
    )


class LenientTopicAdjustmentStep(Protocol):
    """One step of the lenient topic adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientTopicAdjustment, value: float) -> float: ...


@dataclass
class TieredLenientTopicAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientTopicAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientTopicAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientTopicAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientTopicAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientTopicAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLenientTopicAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientTopicAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLenientTopicAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientTopicAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientTopicAdjustmentEngine:
    """Runs the lenient topic adjustment steps in order and keeps a trace of each."""

    steps: list[LenientTopicAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientTopicAdjustment) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[LenientTopicAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_topic_adjustment_engine(flags: Registry) -> LenientTopicAdjustmentEngine:
    return LenientTopicAdjustmentEngine(
        steps=[TieredLenientTopicAdjustmentAdjuster(bounds=[737.0, 2851.0], rates=[1.03, 1.13]), CapLenientTopicAdjustmentAdjuster(cap=4077.0), MinimumLenientTopicAdjustmentAdjuster(minimum=31.0), RoundingLenientTopicAdjustmentAdjuster(step=0.1), FlaggedLenientTopicAdjustmentAdjuster(flags=flags, flag="lenient-topic-adjustment-manual", percent=0.7)],
        trace=[],
        floor=2.7,
        ceiling=40173.3,
    )


@dataclass
class LenientTopicAdjustmentView:
    """How screens and exports show a lenient topic adjustment."""

    code: str
    title: str
    accuracy: str
    contact_email: str
    amount: str
    checksum: str
    grace_days: str
    version: str
    channel: str
    batch_size: str
    status_label: str


def to_lenient_topic_adjustment_view(item: LenientTopicAdjustment) -> LenientTopicAdjustmentView:
    return LenientTopicAdjustmentView(
        code=truncate(item.code, 64),
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        contact_email=truncate(item.contact_email, 40),
        amount=format(item.amount, ".2f"),
        checksum=item.checksum,
        grace_days=str(item.grace_days),
        version=str(item.version),
        channel=truncate(item.channel, 64),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_topic_adjustment_views(items: list[LenientTopicAdjustment]) -> list[LenientTopicAdjustmentView]:
    views: list[LenientTopicAdjustmentView] = []
    for item in items:
        views.append(to_lenient_topic_adjustment_view(item))
    return views


def sum_lenient_topic_adjustment_view(view: LenientTopicAdjustmentView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_amount = float(view.amount)
    parsed_grace_days = int(view.grace_days)
    return parsed_accuracy + parsed_amount + float(parsed_grace_days)


def classify_lenient_topic_adjustment(score: float) -> str:
    """Names the band a lenient topic adjustment score falls in."""
    if score < 42.5:
        return "elevated"
    if score < 54.3:
        return "ok"
    if score < 75.9:
        return "watch"
    if score < 98.5:
        return "high"
    return "minimal"


def lenient_topic_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
