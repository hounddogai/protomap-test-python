"""Lenient notebook snapshots: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientNotebookSnapshotStatus(StrEnum):
    """Where a lenient notebook snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientNotebookSnapshot:
    """The record of a lenient notebook snapshot and its current status."""

    code: str
    name: str
    phone: str
    floor_value: float
    window_days: int
    status: LenientNotebookSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientNotebookSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientNotebookSnapshotStatus) -> bool:
        match self.status:
            case LenientNotebookSnapshotStatus.CREATED:
                return next_ == LenientNotebookSnapshotStatus.VALIDATED or next_ == LenientNotebookSnapshotStatus.PUBLISHED
            case LenientNotebookSnapshotStatus.VALIDATED:
                return next_ == LenientNotebookSnapshotStatus.PUBLISHED or next_ == LenientNotebookSnapshotStatus.RETIRED
            case LenientNotebookSnapshotStatus.PUBLISHED:
                return next_ == LenientNotebookSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: LenientNotebookSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient notebook snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(self.floor_value + float(self.window_days), 2)

    def copy(self) -> LenientNotebookSnapshot:
        return LenientNotebookSnapshot(
            code=self.code,
            name=self.name,
            phone=self.phone,
            floor_value=self.floor_value,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_notebook_snapshot(code: str, name: str) -> LenientNotebookSnapshot:
    """Starts a lenient notebook snapshot in status created."""
    return LenientNotebookSnapshot(
        code=code,
        name=name,
        phone="",
        floor_value=0.0,
        window_days=0,
        status=LenientNotebookSnapshotStatus.CREATED,
    )


class LenientNotebookSnapshotRule(Protocol):
    """A rule a lenient notebook snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LenientNotebookSnapshot) -> list[str]: ...


@dataclass
class LenientNotebookSnapshotWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientNotebookSnapshot) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientNotebookSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: LenientNotebookSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientNotebookSnapshotAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: LenientNotebookSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is duplicated"]
        return []


@dataclass
class LenientNotebookSnapshotFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientNotebookSnapshot) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LenientNotebookSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: LenientNotebookSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientNotebookSnapshotValidator:
    """Runs every rule of a lenient notebook snapshot."""

    rules: list[LenientNotebookSnapshotRule]

    def validate(self, item: LenientNotebookSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientNotebookSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientNotebookSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_notebook_snapshot_validator() -> LenientNotebookSnapshotValidator:
    return LenientNotebookSnapshotValidator(
        rules=[LenientNotebookSnapshotWindowDaysRangeRule(min=80, max=1000), LenientNotebookSnapshotCodePrefixRule(prefix="X"), LenientNotebookSnapshotAllowedPhoneRule(allowed=["adaptive"]), LenientNotebookSnapshotFloorValueRangeRule(min=0.1, max=2256.2), LenientNotebookSnapshotCodeLengthRule(max_length=1000)],
    )


def lenient_notebook_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def lenient_notebook_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
