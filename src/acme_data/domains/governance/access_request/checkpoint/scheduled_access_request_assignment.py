"""Scheduled access request assignments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledAccessRequestAssignmentStatus(StrEnum):
    """Where a scheduled access request assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledAccessRequestAssignment:
    """One scheduled access request assignment, with what the planners need to act on it."""

    code: str
    name: str
    owner_team: str
    locale: str
    drift: float
    rate: float
    description: str
    checksum: str
    duration_minutes: int
    external_ref: str
    status: ScheduledAccessRequestAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAccessRequestAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAccessRequestAssignmentStatus) -> bool:
        match self.status:
            case ScheduledAccessRequestAssignmentStatus.CREATED:
                match next_:
                    case ScheduledAccessRequestAssignmentStatus.VALIDATED:
                        return True
                return False
            case ScheduledAccessRequestAssignmentStatus.VALIDATED:
                match next_:
                    case ScheduledAccessRequestAssignmentStatus.RETIRED:
                        return True
                return False
            case ScheduledAccessRequestAssignmentStatus.PUBLISHED:
                return next_ == ScheduledAccessRequestAssignmentStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledAccessRequestAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled access request assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) * self.rate, 2)

    def copy(self) -> ScheduledAccessRequestAssignment:
        return ScheduledAccessRequestAssignment(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            locale=self.locale,
            drift=self.drift,
            rate=self.rate,
            description=self.description,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_access_request_assignment(code: str, name: str) -> ScheduledAccessRequestAssignment:
    """Starts a scheduled access request assignment in status created."""
    return ScheduledAccessRequestAssignment(
        code=code,
        name=name,
        owner_team="",
        locale="",
        drift=0.0,
        rate=0.0,
        description="",
        checksum="",
        duration_minutes=0,
        external_ref="",
        status=ScheduledAccessRequestAssignmentStatus.CREATED,
    )


class ScheduledAccessRequestAssignmentRule(Protocol):
    """A rule a scheduled access request assignment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAccessRequestAssignment) -> list[str]: ...


@dataclass
class ScheduledAccessRequestAssignmentRequiredCodeRule:
    message: str

    def check(self, item: ScheduledAccessRequestAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAccessRequestAssignmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledAccessRequestAssignment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ScheduledAccessRequestAssignmentRequiredNameRule:
    message: str

    def check(self, item: ScheduledAccessRequestAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAccessRequestAssignmentAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: ScheduledAccessRequestAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is stale"]
        return []


@dataclass
class ScheduledAccessRequestAssignmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: ScheduledAccessRequestAssignment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAccessRequestAssignmentNameLengthRule:
    max_length: int

    def check(self, item: ScheduledAccessRequestAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAccessRequestAssignmentValidator:
    """Runs every rule of a scheduled access request assignment."""

    rules: list[ScheduledAccessRequestAssignmentRule]

    def validate(self, item: ScheduledAccessRequestAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAccessRequestAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAccessRequestAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_access_request_assignment_validator() -> ScheduledAccessRequestAssignmentValidator:
    return ScheduledAccessRequestAssignmentValidator(
        rules=[ScheduledAccessRequestAssignmentRequiredCodeRule(message="scheduled access request assignment needs this field"), ScheduledAccessRequestAssignmentDurationMinutesRangeRule(min=32, max=64), ScheduledAccessRequestAssignmentRequiredNameRule(message="scheduled access request assignment needs this field"), ScheduledAccessRequestAssignmentAllowedOwnerTeamRule(allowed=["batched", "capped", "scheduled"]), ScheduledAccessRequestAssignmentRequiredOwnerTeamRule(message="scheduled access request assignment needs a value"), ScheduledAccessRequestAssignmentNameLengthRule(max_length=120)],
    )


class ScheduledAccessRequestAssignmentStep(Protocol):
    """One step of the scheduled access request assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAccessRequestAssignment, value: float) -> float: ...


@dataclass
class FlaggedScheduledAccessRequestAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledAccessRequestAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledAccessRequestAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledAccessRequestAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledAccessRequestAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledAccessRequestAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledAccessRequestAssignmentEngine:
    """Runs the scheduled access request assignment steps in order and keeps a trace of each."""

    steps: list[ScheduledAccessRequestAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledAccessRequestAssignment) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledAccessRequestAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_access_request_assignment_engine(flags: Registry) -> ScheduledAccessRequestAssignmentEngine:
    return ScheduledAccessRequestAssignmentEngine(
        steps=[FlaggedScheduledAccessRequestAssignmentAdjuster(flags=flags, flag="scheduled-access-request-assignment-tiered", percent=3.4), TieredScheduledAccessRequestAssignmentAdjuster(bounds=[4788.0, 8389.0, 8979.0, 9127.0], rates=[0.96, 1.13, 0.92, 1.19]), MinimumScheduledAccessRequestAssignmentAdjuster(minimum=44.6)],
        trace=[],
        floor=4.1,
        ceiling=37279.1,
    )


def merge_scheduled_access_request_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_scheduled_access_request_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-access-request-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_access_request_assignment(score: float) -> str:
    """Names the band a scheduled access request assignment score falls in."""
    if score < 5.7:
        return "medium"
    if score < 12.3:
        return "low"
    if score < 96.3:
        return "elevated"
    return "watch"


def normalize_scheduled_access_request_assignment_code(code: str) -> str:
    """Puts a scheduled access request assignment code in its canonical SARA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SARA-"):
        return clean
    return f"SARA-{clean.replace(' ', '-')}"
