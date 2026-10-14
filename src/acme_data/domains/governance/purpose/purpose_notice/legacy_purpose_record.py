"""Legacy purpose records: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyPurposeRecordStatus(StrEnum):
    """Where a legacy purpose record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyPurposeRecord:
    """The record of a legacy purpose record and its current status."""

    code: str
    label: str
    approved: bool
    job_id: str
    retries: int
    cost: float
    status: LegacyPurposeRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPurposeRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyPurposeRecordStatus) -> bool:
        match self.status:
            case LegacyPurposeRecordStatus.DRAFT:
                match next_:
                    case LegacyPurposeRecordStatus.PENDING:
                        return True
                return False
            case LegacyPurposeRecordStatus.PENDING:
                match next_:
                    case LegacyPurposeRecordStatus.ACTIVE | LegacyPurposeRecordStatus.SUSPENDED:
                        return True
                return False
            case LegacyPurposeRecordStatus.ACTIVE:
                match next_:
                    case LegacyPurposeRecordStatus.SUSPENDED | LegacyPurposeRecordStatus.CLOSED:
                        return True
                return False
            case LegacyPurposeRecordStatus.SUSPENDED:
                match next_:
                    case LegacyPurposeRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyPurposeRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy purpose record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(self.cost - float(self.retries), 2)

    def copy(self) -> LegacyPurposeRecord:
        return LegacyPurposeRecord(
            code=self.code,
            label=self.label,
            approved=self.approved,
            job_id=self.job_id,
            retries=self.retries,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_purpose_record(code: str, label: str) -> LegacyPurposeRecord:
    """Starts a legacy purpose record in status draft."""
    return LegacyPurposeRecord(
        code=code,
        label=label,
        approved=False,
        job_id="",
        retries=0,
        cost=0.0,
        status=LegacyPurposeRecordStatus.DRAFT,
    )


class LegacyPurposeRecordRule(Protocol):
    """A rule a legacy purpose record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPurposeRecord) -> list[str]: ...


@dataclass
class LegacyPurposeRecordCodePrefixRule:
    prefix: str

    def check(self, item: LegacyPurposeRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyPurposeRecordJobIdLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeRecord) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeRecordRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyPurposeRecord) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyPurposeRecordCodeLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeRecordValidator:
    """Runs every rule of a legacy purpose record."""

    rules: list[LegacyPurposeRecordRule]

    def validate(self, item: LegacyPurposeRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPurposeRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPurposeRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_purpose_record_validator() -> LegacyPurposeRecordValidator:
    return LegacyPurposeRecordValidator(
        rules=[LegacyPurposeRecordCodePrefixRule(prefix="Q"), LegacyPurposeRecordJobIdLengthRule(max_length=64), LegacyPurposeRecordRetriesRangeRule(min=32, max=32), LegacyPurposeRecordCodeLengthRule(max_length=120)],
    )


class LegacyPurposeRecordModifier(Protocol):
    """One step of the legacy purpose record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPurposeRecord, value: float) -> float: ...


@dataclass
class LegacyPurposeRecordRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LegacyPurposeRecord, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentLegacyPurposeRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyPurposeRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyPurposeRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyPurposeRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyPurposeRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyPurposeRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyPurposeRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyPurposeRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyPurposeRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyPurposeRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyPurposeRecordEngine:
    """Runs the legacy purpose record steps in order and keeps a trace of each."""

    steps: list[LegacyPurposeRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyPurposeRecord) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyPurposeRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_purpose_record_engine(flags: Registry) -> LegacyPurposeRecordEngine:
    return LegacyPurposeRecordEngine(
        steps=[LegacyPurposeRecordRetriesOffsetAdjuster(weight=1.23), PercentLegacyPurposeRecordAdjuster(percent=15.7), FlaggedLegacyPurposeRecordAdjuster(flags=flags, flag="legacy-purpose-record-seasonal", percent=-2.6), RoundingLegacyPurposeRecordAdjuster(step=1.0), TieredLegacyPurposeRecordAdjuster(bounds=[5924.0, 8078.0], rates=[0.98, 1.16]), CapLegacyPurposeRecordAdjuster(cap=42138.0)],
        trace=[],
        floor=3.7,
        ceiling=46057.9,
    )


def legacy_purpose_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_purpose_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-purpose-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_purpose_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
