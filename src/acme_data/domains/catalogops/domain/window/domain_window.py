"""Domain windows: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DomainWindowStatus(StrEnum):
    """Where a domain window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DomainWindow:
    """A domain window. Its code is unique within a tenant."""

    code: str
    label: str
    created_at: int
    window_days: int
    segment: str
    unit: str
    model_id: str
    ends_at: int
    weight: float
    watermark: int
    category: str
    status: DomainWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DomainWindowStatus) -> bool:
        match self.status:
            case DomainWindowStatus.REQUESTED:
                return next_ == DomainWindowStatus.GRANTED or next_ == DomainWindowStatus.EXPIRED
            case DomainWindowStatus.GRANTED:
                return next_ == DomainWindowStatus.REVOKED or next_ == DomainWindowStatus.EXPIRED
            case DomainWindowStatus.REVOKED:
                return next_ == DomainWindowStatus.EXPIRED
        return False

    def move_to(self, next_: DomainWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.created_at) * float(self.ends_at), 2)

    def copy(self) -> DomainWindow:
        return DomainWindow(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            window_days=self.window_days,
            segment=self.segment,
            unit=self.unit,
            model_id=self.model_id,
            ends_at=self.ends_at,
            weight=self.weight,
            watermark=self.watermark,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_domain_window(code: str, label: str) -> DomainWindow:
    """Starts a domain window in status requested."""
    return DomainWindow(
        code=code,
        label=label,
        created_at=0,
        window_days=0,
        segment="",
        unit="",
        model_id="",
        ends_at=0,
        weight=0.0,
        watermark=0,
        category="",
        status=DomainWindowStatus.REQUESTED,
    )


class DomainWindowRule(Protocol):
    """A rule a domain window must pass. Check returns its problems, or none."""

    def check(self, item: DomainWindow) -> list[str]: ...


@dataclass
class DomainWindowWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DomainWindow) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainWindowRequiredCodeRule:
    message: str

    def check(self, item: DomainWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainWindowRequiredUnitRule:
    message: str

    def check(self, item: DomainWindow) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainWindowSegmentLengthRule:
    max_length: int

    def check(self, item: DomainWindow) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainWindowUnitLengthRule:
    max_length: int

    def check(self, item: DomainWindow) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainWindowValidator:
    """Runs every rule of a domain window."""

    rules: list[DomainWindowRule]

    def validate(self, item: DomainWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_window_validator() -> DomainWindowValidator:
    return DomainWindowValidator(
        rules=[DomainWindowWindowDaysRangeRule(min=16, max=120), DomainWindowRequiredCodeRule(message="domain window needs this field"), DomainWindowRequiredUnitRule(message="domain window needs an entry"), DomainWindowSegmentLengthRule(max_length=3600), DomainWindowUnitLengthRule(max_length=64)],
    )


def normalize_domain_window_code(code: str) -> str:
    """Puts a domain window code in its canonical DW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DW-"):
        return clean
    return f"DW-{clean.replace(' ', '-')}"


def probe_domain_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def domain_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
