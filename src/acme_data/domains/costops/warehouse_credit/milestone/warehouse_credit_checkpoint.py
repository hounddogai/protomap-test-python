"""Warehouse credit checkpoints: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WarehouseCreditCheckpointStatus(StrEnum):
    """Where a warehouse credit checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditCheckpoint:
    """A warehouse credit checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    floor_value: float
    capacity: int
    expires_at: int
    active: bool
    status: WarehouseCreditCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditCheckpointStatus) -> bool:
        match self.status:
            case WarehouseCreditCheckpointStatus.DRAFT:
                match next_:
                    case WarehouseCreditCheckpointStatus.PENDING | WarehouseCreditCheckpointStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditCheckpointStatus.PENDING:
                return next_ == WarehouseCreditCheckpointStatus.SUSPENDED or next_ == WarehouseCreditCheckpointStatus.CLOSED
            case WarehouseCreditCheckpointStatus.ACTIVE:
                match next_:
                    case WarehouseCreditCheckpointStatus.SUSPENDED:
                        return True
                return False
            case WarehouseCreditCheckpointStatus.SUSPENDED:
                return next_ == WarehouseCreditCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: WarehouseCreditCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'warehouse credit checkpoint'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.capacity) * float(self.expires_at), 2)

    def copy(self) -> WarehouseCreditCheckpoint:
        return WarehouseCreditCheckpoint(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            floor_value=self.floor_value,
            capacity=self.capacity,
            expires_at=self.expires_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_warehouse_credit_checkpoint(code: str, name: str) -> WarehouseCreditCheckpoint:
    """Starts a warehouse credit checkpoint in status draft."""
    return WarehouseCreditCheckpoint(
        code=code,
        name=name,
        window_days=0,
        floor_value=0.0,
        capacity=0,
        expires_at=0,
        active=False,
        status=WarehouseCreditCheckpointStatus.DRAFT,
    )


class WarehouseCreditCheckpointRule(Protocol):
    """A rule a warehouse credit checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditCheckpoint) -> list[str]: ...


@dataclass
class WarehouseCreditCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditCheckpointActiveGuardRule:
    limit: int

    def check(self, item: WarehouseCreditCheckpoint) -> list[str]:
        if item.active and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while active"]
        return []


@dataclass
class WarehouseCreditCheckpointRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditCheckpointValidator:
    """Runs every rule of a warehouse credit checkpoint."""

    rules: list[WarehouseCreditCheckpointRule]

    def validate(self, item: WarehouseCreditCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_checkpoint_validator() -> WarehouseCreditCheckpointValidator:
    return WarehouseCreditCheckpointValidator(
        rules=[WarehouseCreditCheckpointCodeLengthRule(max_length=32), WarehouseCreditCheckpointCodePrefixRule(prefix="OPS"), WarehouseCreditCheckpointActiveGuardRule(limit=32), WarehouseCreditCheckpointRequiredCodeRule(message="warehouse credit checkpoint needs a value")],
    )


def warehouse_credit_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def warehouse_credit_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
