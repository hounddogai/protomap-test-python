"""Default schedule digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DefaultScheduleDigestStatus(StrEnum):
    """Where a default schedule digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultScheduleDigest:
    """One default schedule digest, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    locale: str
    drift: float
    label: str
    updated_at: int
    cost: float
    source: str
    approved: bool
    watermark: int
    status: DefaultScheduleDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultScheduleDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultScheduleDigestStatus) -> bool:
        match self.status:
            case DefaultScheduleDigestStatus.DRAFT:
                match next_:
                    case DefaultScheduleDigestStatus.SUSPENDED | DefaultScheduleDigestStatus.CLOSED:
                        return True
                return False
            case DefaultScheduleDigestStatus.PENDING:
                return next_ == DefaultScheduleDigestStatus.SUSPENDED or next_ == DefaultScheduleDigestStatus.CLOSED
            case DefaultScheduleDigestStatus.ACTIVE:
                return next_ == DefaultScheduleDigestStatus.SUSPENDED or next_ == DefaultScheduleDigestStatus.CLOSED
            case DefaultScheduleDigestStatus.SUSPENDED:
                return next_ == DefaultScheduleDigestStatus.CLOSED
        return False

    def move_to(self, next_: DefaultScheduleDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schedule digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(float(self.updated_at) - self.drift, 2)

    def copy(self) -> DefaultScheduleDigest:
        return DefaultScheduleDigest(
            code=self.code,
            title=self.title,
            channel=self.channel,
            locale=self.locale,
            drift=self.drift,
            label=self.label,
            updated_at=self.updated_at,
            cost=self.cost,
            source=self.source,
            approved=self.approved,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_schedule_digest(code: str, title: str) -> DefaultScheduleDigest:
    """Starts a default schedule digest in status draft."""
    return DefaultScheduleDigest(
        code=code,
        title=title,
        channel="",
        locale="",
        drift=0.0,
        label="",
        updated_at=0,
        cost=0.0,
        source="",
        approved=False,
        watermark=0,
        status=DefaultScheduleDigestStatus.DRAFT,
    )


class DefaultScheduleDigestRule(Protocol):
    """A rule a default schedule digest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultScheduleDigest) -> list[str]: ...


@dataclass
class DefaultScheduleDigestTitleLengthRule:
    max_length: int

    def check(self, item: DefaultScheduleDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultScheduleDigestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DefaultScheduleDigest) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class DefaultScheduleDigestCodePrefixRule:
    prefix: str

    def check(self, item: DefaultScheduleDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultScheduleDigestCodeLengthRule:
    max_length: int

    def check(self, item: DefaultScheduleDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultScheduleDigestRequiredTitleRule:
    message: str

    def check(self, item: DefaultScheduleDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultScheduleDigestRequiredCodeRule:
    message: str

    def check(self, item: DefaultScheduleDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultScheduleDigestValidator:
    """Runs every rule of a default schedule digest."""

    rules: list[DefaultScheduleDigestRule]

    def validate(self, item: DefaultScheduleDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultScheduleDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultScheduleDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schedule_digest_validator() -> DefaultScheduleDigestValidator:
    return DefaultScheduleDigestValidator(
        rules=[DefaultScheduleDigestTitleLengthRule(max_length=3600), DefaultScheduleDigestWatermarkRangeRule(min=32, max=64), DefaultScheduleDigestCodePrefixRule(prefix="ACM"), DefaultScheduleDigestCodeLengthRule(max_length=80), DefaultScheduleDigestRequiredTitleRule(message="default schedule digest needs this field"), DefaultScheduleDigestRequiredCodeRule(message="default schedule digest needs this field")],
    )


class DefaultScheduleDigestModifier(Protocol):
    """One step of the default schedule digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultScheduleDigest, value: float) -> float: ...


@dataclass
class CapDefaultScheduleDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultScheduleDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDefaultScheduleDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultScheduleDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultScheduleDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultScheduleDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultScheduleDigestEngine:
    """Runs the default schedule digest steps in order and keeps a trace of each."""

    steps: list[DefaultScheduleDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultScheduleDigest) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[DefaultScheduleDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_schedule_digest_engine(flags: Registry) -> DefaultScheduleDigestEngine:
    return DefaultScheduleDigestEngine(
        steps=[CapDefaultScheduleDigestAdjuster(cap=18364.0), TieredDefaultScheduleDigestAdjuster(bounds=[1496.0, 2654.0, 6415.0], rates=[1.13, 1.17, 1.0]), FlaggedDefaultScheduleDigestAdjuster(flags=flags, flag="default-schedule-digest-batched", percent=-0.4)],
        trace=[],
        floor=3.2,
        ceiling=16087.0,
    )


def default_schedule_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def default_schedule_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_default_schedule_digest_code(code: str) -> str:
    """Puts a default schedule digest code in its canonical DSD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSD-"):
        return clean
    return f"DSD-{clean.replace(' ', '-')}"


def default_schedule_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27704.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27704.0:
            break
        spent += amount
        accepted += 1
    return accepted
