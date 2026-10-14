"""Purpose slots: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PurposeSlotStatus(StrEnum):
    """Where a purpose slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PurposeSlot:
    """A purpose slot as the purpose team keeps it."""

    code: str
    label: str
    phone: str
    retries: int
    limit: int
    owner_id: str
    starts_at: int
    rate: float
    title: str
    status: PurposeSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PurposeSlotStatus) -> bool:
        match self.status:
            case PurposeSlotStatus.DRAFT:
                match next_:
                    case PurposeSlotStatus.ACTIVE:
                        return True
                return False
            case PurposeSlotStatus.PENDING:
                return next_ == PurposeSlotStatus.ACTIVE or next_ == PurposeSlotStatus.SUSPENDED
            case PurposeSlotStatus.ACTIVE:
                match next_:
                    case PurposeSlotStatus.CLOSED:
                        return True
                return False
            case PurposeSlotStatus.SUSPENDED:
                return next_ == PurposeSlotStatus.CLOSED
        return False

    def move_to(self, next_: PurposeSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.limit) * float(self.starts_at), 2)

    def copy(self) -> PurposeSlot:
        return PurposeSlot(
            code=self.code,
            label=self.label,
            phone=self.phone,
            retries=self.retries,
            limit=self.limit,
            owner_id=self.owner_id,
            starts_at=self.starts_at,
            rate=self.rate,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_purpose_slot(code: str, label: str) -> PurposeSlot:
    """Starts a purpose slot in status draft."""
    return PurposeSlot(
        code=code,
        label=label,
        phone="",
        retries=0,
        limit=0,
        owner_id="",
        starts_at=0,
        rate=0.0,
        title="",
        status=PurposeSlotStatus.DRAFT,
    )


class PurposeSlotRule(Protocol):
    """A rule a purpose slot must pass. Check returns its problems, or none."""

    def check(self, item: PurposeSlot) -> list[str]: ...


@dataclass
class PurposeSlotPhoneLengthRule:
    max_length: int

    def check(self, item: PurposeSlot) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeSlotCodePrefixRule:
    prefix: str

    def check(self, item: PurposeSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeSlotLabelLengthRule:
    max_length: int

    def check(self, item: PurposeSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeSlotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PurposeSlot) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeSlotCodeLengthRule:
    max_length: int

    def check(self, item: PurposeSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeSlotValidator:
    """Runs every rule of a purpose slot."""

    rules: list[PurposeSlotRule]

    def validate(self, item: PurposeSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_slot_validator() -> PurposeSlotValidator:
    return PurposeSlotValidator(
        rules=[PurposeSlotPhoneLengthRule(max_length=32), PurposeSlotCodePrefixRule(prefix="Q"), PurposeSlotLabelLengthRule(max_length=3600), PurposeSlotRetriesRangeRule(min=120, max=3600), PurposeSlotCodeLengthRule(max_length=64)],
    )


class PurposeSlotStep(Protocol):
    """One step of the purpose slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeSlot, value: float) -> float: ...


@dataclass
class RoundingPurposeSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PurposeSlotLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: PurposeSlot, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class CapPurposeSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPurposeSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPurposeSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PurposeSlotEngine:
    """Runs the purpose slot steps in order and keeps a trace of each."""

    steps: list[PurposeSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeSlot) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[PurposeSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_slot_engine(flags: Registry) -> PurposeSlotEngine:
    return PurposeSlotEngine(
        steps=[RoundingPurposeSlotAdjuster(step=0.05), PurposeSlotLimitOffsetAdjuster(weight=1.19), CapPurposeSlotAdjuster(cap=20639.0), FlaggedPurposeSlotAdjuster(flags=flags, flag="purpose-slot-default", percent=-5.9), MinimumPurposeSlotAdjuster(minimum=33.6)],
        trace=[],
        floor=4.4,
        ceiling=69020.8,
    )


def probe_purpose_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
