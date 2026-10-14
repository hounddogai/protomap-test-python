"""Global rollback snapshots: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalRollbackSnapshotStatus(StrEnum):
    """Where a global rollback snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalRollbackSnapshot:
    """A global rollback snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    external_ref: str
    checksum: str
    segment: str
    model_id: str
    revision: int
    unit: str
    starts_at: int
    status: GlobalRollbackSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRollbackSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalRollbackSnapshotStatus) -> bool:
        match self.status:
            case GlobalRollbackSnapshotStatus.NEW:
                return next_ == GlobalRollbackSnapshotStatus.RUNNING or next_ == GlobalRollbackSnapshotStatus.FAILED
            case GlobalRollbackSnapshotStatus.QUEUED:
                return next_ == GlobalRollbackSnapshotStatus.DONE
            case GlobalRollbackSnapshotStatus.RUNNING:
                match next_:
                    case GlobalRollbackSnapshotStatus.FAILED:
                        return True
                return False
            case GlobalRollbackSnapshotStatus.DONE:
                match next_:
                    case GlobalRollbackSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRollbackSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rollback snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.revision) - float(self.expires_at), 2)

    def copy(self) -> GlobalRollbackSnapshot:
        return GlobalRollbackSnapshot(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            external_ref=self.external_ref,
            checksum=self.checksum,
            segment=self.segment,
            model_id=self.model_id,
            revision=self.revision,
            unit=self.unit,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_rollback_snapshot(code: str, title: str) -> GlobalRollbackSnapshot:
    """Starts a global rollback snapshot in status new."""
    return GlobalRollbackSnapshot(
        code=code,
        title=title,
        expires_at=0,
        external_ref="",
        checksum="",
        segment="",
        model_id="",
        revision=0,
        unit="",
        starts_at=0,
        status=GlobalRollbackSnapshotStatus.NEW,
    )


class GlobalRollbackSnapshotRule(Protocol):
    """A rule a global rollback snapshot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRollbackSnapshot) -> list[str]: ...


@dataclass
class GlobalRollbackSnapshotStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRollbackSnapshot) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class GlobalRollbackSnapshotRequiredTitleRule:
    message: str

    def check(self, item: GlobalRollbackSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRollbackSnapshotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRollbackSnapshot) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class GlobalRollbackSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRollbackSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRollbackSnapshotValidator:
    """Runs every rule of a global rollback snapshot."""

    rules: list[GlobalRollbackSnapshotRule]

    def validate(self, item: GlobalRollbackSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalRollbackSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRollbackSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rollback_snapshot_validator() -> GlobalRollbackSnapshotValidator:
    return GlobalRollbackSnapshotValidator(
        rules=[GlobalRollbackSnapshotStartsAtRangeRule(min=32, max=80), GlobalRollbackSnapshotRequiredTitleRule(message="global rollback snapshot needs a value"), GlobalRollbackSnapshotExpiresAtRangeRule(min=1000, max=86400), GlobalRollbackSnapshotCodeLengthRule(max_length=80)],
    )


def normalize_global_rollback_snapshot_code(code: str) -> str:
    """Puts a global rollback snapshot code in its canonical GRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRS-"):
        return clean
    return f"GRS-{clean.replace(' ', '-')}"


def global_rollback_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50953.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50953.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_rollback_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
