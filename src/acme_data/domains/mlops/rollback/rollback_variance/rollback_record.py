"""Rollback records: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RollbackRecordStatus(StrEnum):
    """Where a rollback record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollbackRecord:
    """One rollback record, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    description: str
    priority: int
    schema_version: int
    active: bool
    floor_value: float
    name: str
    status: RollbackRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollbackRecordStatus) -> bool:
        match self.status:
            case RollbackRecordStatus.NEW:
                return next_ == RollbackRecordStatus.DONE
            case RollbackRecordStatus.QUEUED:
                match next_:
                    case RollbackRecordStatus.DONE:
                        return True
                return False
            case RollbackRecordStatus.RUNNING:
                return next_ == RollbackRecordStatus.DONE or next_ == RollbackRecordStatus.FAILED
            case RollbackRecordStatus.DONE:
                match next_:
                    case RollbackRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(self.floor_value + float(self.priority), 2)

    def copy(self) -> RollbackRecord:
        return RollbackRecord(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            description=self.description,
            priority=self.priority,
            schema_version=self.schema_version,
            active=self.active,
            floor_value=self.floor_value,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rollback_record(code: str, title: str) -> RollbackRecord:
    """Starts a rollback record in status new."""
    return RollbackRecord(
        code=code,
        title=title,
        owner_team="",
        description="",
        priority=0,
        schema_version=0,
        active=False,
        floor_value=0.0,
        name="",
        status=RollbackRecordStatus.NEW,
    )


class RollbackRecordRule(Protocol):
    """A rule a rollback record must pass. Check returns its problems, or none."""

    def check(self, item: RollbackRecord) -> list[str]: ...


@dataclass
class RollbackRecordTitleLengthRule:
    max_length: int

    def check(self, item: RollbackRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackRecordAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: RollbackRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is expired"]
        return []


@dataclass
class RollbackRecordCodeLengthRule:
    max_length: int

    def check(self, item: RollbackRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackRecordRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollbackRecord) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackRecordRequiredCodeRule:
    message: str

    def check(self, item: RollbackRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackRecordValidator:
    """Runs every rule of a rollback record."""

    rules: list[RollbackRecordRule]

    def validate(self, item: RollbackRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_record_validator() -> RollbackRecordValidator:
    return RollbackRecordValidator(
        rules=[RollbackRecordTitleLengthRule(max_length=255), RollbackRecordAllowedDescriptionRule(allowed=[]), RollbackRecordCodeLengthRule(max_length=16), RollbackRecordRequiredOwnerTeamRule(message="rollback record needs a value"), RollbackRecordRequiredCodeRule(message="rollback record needs an entry")],
    )


class RollbackRecordFactor(Protocol):
    """One step of the rollback record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackRecord, value: float) -> float: ...


@dataclass
class PercentRollbackRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackRecordPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: RollbackRecord, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class OwnerTeamRollbackRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RollbackRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollbackRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollbackRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackRecordEngine:
    """Runs the rollback record steps in order and keeps a trace of each."""

    steps: list[RollbackRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackRecord) -> float:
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

    def evaluate_all(self, items: list[RollbackRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_record_engine(flags: Registry) -> RollbackRecordEngine:
    return RollbackRecordEngine(
        steps=[PercentRollbackRecordAdjuster(percent=13.6), RollbackRecordPriorityOffsetAdjuster(weight=1.52), OwnerTeamRollbackRecordAdjuster(factors={"west": 1.33, "online": 1.2, "retail": 0.79}), CapRollbackRecordAdjuster(cap=6241.0), FlaggedRollbackRecordAdjuster(flags=flags, flag="rollback-record-batched", percent=3.0)],
        trace=[],
        floor=0.1,
        ceiling=56039.6,
    )


def rollback_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_rollback_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rollback_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19160.0:
            break
        spent += amount
        accepted += 1
    return accepted
