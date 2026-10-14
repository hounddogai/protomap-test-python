"""Rolling join path profiles: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.window.join_path_record import JoinPathRecord, join_path_record_bucket
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RollingJoinPathProfileStatus(StrEnum):
    """Where a rolling join path profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingJoinPathProfile:
    """A rolling join path profile as the join path team keeps it."""

    code: str
    title: str
    channel: str
    summary: str
    window_days: int
    ratio: float
    priority: int
    status: RollingJoinPathProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingJoinPathProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingJoinPathProfileStatus) -> bool:
        match self.status:
            case RollingJoinPathProfileStatus.DRAFT:
                return next_ == RollingJoinPathProfileStatus.CLOSED
            case RollingJoinPathProfileStatus.PENDING:
                match next_:
                    case RollingJoinPathProfileStatus.CLOSED:
                        return True
                return False
            case RollingJoinPathProfileStatus.ACTIVE:
                match next_:
                    case RollingJoinPathProfileStatus.SUSPENDED:
                        return True
                return False
            case RollingJoinPathProfileStatus.SUSPENDED:
                match next_:
                    case RollingJoinPathProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingJoinPathProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling join path profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(float(self.priority) + self.ratio, 2)

    def copy(self) -> RollingJoinPathProfile:
        return RollingJoinPathProfile(
            code=self.code,
            title=self.title,
            channel=self.channel,
            summary=self.summary,
            window_days=self.window_days,
            ratio=self.ratio,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_join_path_profile(code: str, title: str) -> RollingJoinPathProfile:
    """Starts a rolling join path profile in status draft."""
    return RollingJoinPathProfile(
        code=code,
        title=title,
        channel="",
        summary="",
        window_days=0,
        ratio=0.0,
        priority=0,
        status=RollingJoinPathProfileStatus.DRAFT,
    )


class RollingJoinPathProfileRule(Protocol):
    """A rule a rolling join path profile must pass. Check returns its problems, or none."""

    def check(self, item: RollingJoinPathProfile) -> list[str]: ...


@dataclass
class RollingJoinPathProfileAllowedChannelRule:
    allowed: list[str]

    def check(self, item: RollingJoinPathProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is inconsistent"]
        return []


@dataclass
class RollingJoinPathProfileRequiredChannelRule:
    message: str

    def check(self, item: RollingJoinPathProfile) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingJoinPathProfileChannelLengthRule:
    max_length: int

    def check(self, item: RollingJoinPathProfile) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingJoinPathProfileValidator:
    """Runs every rule of a rolling join path profile."""

    rules: list[RollingJoinPathProfileRule]

    def validate(self, item: RollingJoinPathProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingJoinPathProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingJoinPathProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_join_path_profile_validator() -> RollingJoinPathProfileValidator:
    return RollingJoinPathProfileValidator(
        rules=[RollingJoinPathProfileAllowedChannelRule(allowed=[]), RollingJoinPathProfileRequiredChannelRule(message="rolling join path profile needs a value"), RollingJoinPathProfileChannelLengthRule(max_length=80)],
    )


class RollingJoinPathProfileStep(Protocol):
    """One step of the rolling join path profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingJoinPathProfile, value: float) -> float: ...


@dataclass
class CapRollingJoinPathProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingJoinPathProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingJoinPathProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingJoinPathProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelRollingJoinPathProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollingJoinPathProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingJoinPathProfilePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: RollingJoinPathProfile, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumRollingJoinPathProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingJoinPathProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollingJoinPathProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingJoinPathProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingJoinPathProfileEngine:
    """Runs the rolling join path profile steps in order and keeps a trace of each."""

    steps: list[RollingJoinPathProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingJoinPathProfile) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[RollingJoinPathProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_join_path_profile_engine(flags: Registry) -> RollingJoinPathProfileEngine:
    return RollingJoinPathProfileEngine(
        steps=[CapRollingJoinPathProfileAdjuster(cap=7178.0), FlaggedRollingJoinPathProfileAdjuster(flags=flags, flag="rolling-join-path-profile-capped", percent=-8.6), ChannelRollingJoinPathProfileAdjuster(factors={"south": 0.92, "west": 0.7, "retail": 0.9}), RollingJoinPathProfilePriorityOffsetAdjuster(weight=1.45), MinimumRollingJoinPathProfileAdjuster(minimum=39.4), TieredRollingJoinPathProfileAdjuster(bounds=[4703.0, 5373.0, 7249.0], rates=[0.85, 0.8, 0.89])],
        trace=[],
        floor=4.0,
        ceiling=44385.9,
    )


def rolling_join_path_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rolling_join_path_profile_code(code: str) -> str:
    """Puts a rolling join path profile code in its canonical RJPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RJPP-"):
        return clean
    return f"RJPP-{clean.replace(' ', '-')}"


def classify_rolling_join_path_profile(score: float) -> str:
    """Names the band a rolling join path profile score falls in."""
    if score < 7.4:
        return "low"
    if score < 48.8:
        return "critical"
    if score < 76.9:
        return "medium"
    return "elevated"


def summarize_join_path_records_for_profile(items: list[JoinPathRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_join_path_profiles_from_record(items: list[JoinPathRecord]) -> list[RollingJoinPathProfile]:
    out: list[RollingJoinPathProfile] = []
    for item in items:
        derived = new_rolling_join_path_profile(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_rolling_join_path_profile(item: RollingJoinPathProfile) -> str:
    return join_path_record_bucket(item.projected_load())
