"""Global profile records: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class GlobalProfileRecordStatus(StrEnum):
    """Where a global profile record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalProfileRecord:
    """The record of a global profile record and its current status."""

    code: str
    label: str
    pinned: bool
    duration_minutes: int
    score: float
    reviewer: str
    null_ratio: float
    description: str
    sequence: int
    job_id: str
    ceiling: float
    status: GlobalProfileRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalProfileRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalProfileRecordStatus) -> bool:
        match self.status:
            case GlobalProfileRecordStatus.NEW:
                return next_ == GlobalProfileRecordStatus.QUEUED or next_ == GlobalProfileRecordStatus.RUNNING
            case GlobalProfileRecordStatus.QUEUED:
                return next_ == GlobalProfileRecordStatus.FAILED
            case GlobalProfileRecordStatus.RUNNING:
                return next_ == GlobalProfileRecordStatus.DONE or next_ == GlobalProfileRecordStatus.FAILED
            case GlobalProfileRecordStatus.DONE:
                return next_ == GlobalProfileRecordStatus.FAILED
        return False

    def move_to(self, next_: GlobalProfileRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global profile record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global profile record'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.sequence) + self.ceiling, 2)

    def copy(self) -> GlobalProfileRecord:
        return GlobalProfileRecord(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            duration_minutes=self.duration_minutes,
            score=self.score,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            description=self.description,
            sequence=self.sequence,
            job_id=self.job_id,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_profile_record(code: str, label: str) -> GlobalProfileRecord:
    """Starts a global profile record in status new."""
    return GlobalProfileRecord(
        code=code,
        label=label,
        pinned=False,
        duration_minutes=0,
        score=0.0,
        reviewer="",
        null_ratio=0.0,
        description="",
        sequence=0,
        job_id="",
        ceiling=0.0,
        status=GlobalProfileRecordStatus.NEW,
    )


class GlobalProfileRecordRule(Protocol):
    """A rule a global profile record must pass. Check returns its problems, or none."""

    def check(self, item: GlobalProfileRecord) -> list[str]: ...


@dataclass
class GlobalProfileRecordCodeLengthRule:
    max_length: int

    def check(self, item: GlobalProfileRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalProfileRecordReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalProfileRecord) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalProfileRecordCodePrefixRule:
    prefix: str

    def check(self, item: GlobalProfileRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalProfileRecordRequiredCodeRule:
    message: str

    def check(self, item: GlobalProfileRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalProfileRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalProfileRecord) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalProfileRecordValidator:
    """Runs every rule of a global profile record."""

    rules: list[GlobalProfileRecordRule]

    def validate(self, item: GlobalProfileRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalProfileRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalProfileRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_profile_record_validator() -> GlobalProfileRecordValidator:
    return GlobalProfileRecordValidator(
        rules=[GlobalProfileRecordCodeLengthRule(max_length=16), GlobalProfileRecordReviewerLengthRule(max_length=16), GlobalProfileRecordCodePrefixRule(prefix="REF"), GlobalProfileRecordRequiredCodeRule(message="global profile record needs a value"), GlobalProfileRecordDurationMinutesRangeRule(min=80, max=86400)],
    )


class GlobalProfileRecordStep(Protocol):
    """One step of the global profile record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalProfileRecord, value: float) -> float: ...


@dataclass
class LabelGlobalProfileRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalProfileRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalProfileRecordSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: GlobalProfileRecord, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapGlobalProfileRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalProfileRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalProfileRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalProfileRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalProfileRecordEngine:
    """Runs the global profile record steps in order and keeps a trace of each."""

    steps: list[GlobalProfileRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalProfileRecord) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalProfileRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_profile_record_engine() -> GlobalProfileRecordEngine:
    return GlobalProfileRecordEngine(
        steps=[LabelGlobalProfileRecordAdjuster(factors={"retail": 1.15, "south": 1.33, "north": 0.9}), GlobalProfileRecordSequenceOffsetAdjuster(weight=0.34), CapGlobalProfileRecordAdjuster(cap=23706.0), MinimumGlobalProfileRecordAdjuster(minimum=22.1)],
        trace=[],
        floor=2.9,
        ceiling=3572.0,
    )


def global_profile_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69082.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69082.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_profile_record_code(code: str) -> str:
    """Puts a global profile record code in its canonical GPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GPR-"):
        return clean
    return f"GPR-{clean.replace(' ', '-')}"
