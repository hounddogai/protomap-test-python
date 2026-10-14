"""Export groups: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class ExportGroupStatus(StrEnum):
    """Where a export group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExportGroup:
    """A export group as the export team keeps it."""

    code: str
    label: str
    checksum: str
    currency: str
    source: str
    visible: bool
    sample_rate: float
    status: ExportGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExportGroupStatus) -> bool:
        match self.status:
            case ExportGroupStatus.IDLE:
                match next_:
                    case ExportGroupStatus.READY | ExportGroupStatus.DRAINING:
                        return True
                return False
            case ExportGroupStatus.WARMING:
                match next_:
                    case ExportGroupStatus.DRAINING | ExportGroupStatus.STOPPED:
                        return True
                return False
            case ExportGroupStatus.READY:
                match next_:
                    case ExportGroupStatus.DRAINING:
                        return True
                return False
            case ExportGroupStatus.DRAINING:
                return next_ == ExportGroupStatus.STOPPED
        return False

    def move_to(self, next_: ExportGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'export group'} {self.code}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> ExportGroup:
        return ExportGroup(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            currency=self.currency,
            source=self.source,
            visible=self.visible,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_export_group(code: str, label: str) -> ExportGroup:
    """Starts a export group in status idle."""
    return ExportGroup(
        code=code,
        label=label,
        checksum="",
        currency="",
        source="",
        visible=False,
        sample_rate=0.0,
        status=ExportGroupStatus.IDLE,
    )


class ExportGroupRule(Protocol):
    """A rule a export group must pass. Check returns its problems, or none."""

    def check(self, item: ExportGroup) -> list[str]: ...


@dataclass
class ExportGroupRequiredCodeRule:
    message: str

    def check(self, item: ExportGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportGroupCurrencyLengthRule:
    max_length: int

    def check(self, item: ExportGroup) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportGroupSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ExportGroup) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportGroupValidator:
    """Runs every rule of a export group."""

    rules: list[ExportGroupRule]

    def validate(self, item: ExportGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_group_validator() -> ExportGroupValidator:
    return ExportGroupValidator(
        rules=[ExportGroupRequiredCodeRule(message="export group needs a value"), ExportGroupCurrencyLengthRule(max_length=120), ExportGroupSampleRateRangeRule(min=0.0, max=2090.9)],
    )


def classify_export_group(score: float) -> str:
    """Names the band a export group score falls in."""
    if score < 35.7:
        return "elevated"
    if score < 50.9:
        return "low"
    if score < 65.7:
        return "high"
    return "medium"


def merge_export_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
