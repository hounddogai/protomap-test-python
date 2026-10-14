"""Primary experiment notices: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryExperimentNoticeStatus(StrEnum):
    """Where a primary experiment notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryExperimentNotice:
    """One primary experiment notice, with what the planners need to act on it."""

    code: str
    name: str
    created_at: int
    approved: bool
    notes: str
    status: PrimaryExperimentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExperimentNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExperimentNoticeStatus) -> bool:
        match self.status:
            case PrimaryExperimentNoticeStatus.DRAFT:
                return next_ == PrimaryExperimentNoticeStatus.PENDING or next_ == PrimaryExperimentNoticeStatus.SUSPENDED
            case PrimaryExperimentNoticeStatus.PENDING:
                match next_:
                    case PrimaryExperimentNoticeStatus.ACTIVE | PrimaryExperimentNoticeStatus.SUSPENDED:
                        return True
                return False
            case PrimaryExperimentNoticeStatus.ACTIVE:
                match next_:
                    case PrimaryExperimentNoticeStatus.CLOSED:
                        return True
                return False
            case PrimaryExperimentNoticeStatus.SUSPENDED:
                return next_ == PrimaryExperimentNoticeStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryExperimentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary experiment notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> PrimaryExperimentNotice:
        return PrimaryExperimentNotice(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            approved=self.approved,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_experiment_notice(code: str, name: str) -> PrimaryExperimentNotice:
    """Starts a primary experiment notice in status draft."""
    return PrimaryExperimentNotice(
        code=code,
        name=name,
        created_at=0,
        approved=False,
        notes="",
        status=PrimaryExperimentNoticeStatus.DRAFT,
    )


class PrimaryExperimentNoticeRule(Protocol):
    """A rule a primary experiment notice must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExperimentNotice) -> list[str]: ...


@dataclass
class PrimaryExperimentNoticeRequiredNotesRule:
    message: str

    def check(self, item: PrimaryExperimentNotice) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExperimentNoticeRequiredCodeRule:
    message: str

    def check(self, item: PrimaryExperimentNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExperimentNoticeCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryExperimentNotice) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryExperimentNoticeNameLengthRule:
    max_length: int

    def check(self, item: PrimaryExperimentNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExperimentNoticeCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryExperimentNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExperimentNoticeAllowedNotesRule:
    allowed: list[str]

    def check(self, item: PrimaryExperimentNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is out of range"]
        return []


@dataclass
class PrimaryExperimentNoticeValidator:
    """Runs every rule of a primary experiment notice."""

    rules: list[PrimaryExperimentNoticeRule]

    def validate(self, item: PrimaryExperimentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExperimentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExperimentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_experiment_notice_validator() -> PrimaryExperimentNoticeValidator:
    return PrimaryExperimentNoticeValidator(
        rules=[PrimaryExperimentNoticeRequiredNotesRule(message="primary experiment notice needs a value"), PrimaryExperimentNoticeRequiredCodeRule(message="primary experiment notice needs this field"), PrimaryExperimentNoticeCreatedAtRangeRule(min=16, max=255), PrimaryExperimentNoticeNameLengthRule(max_length=64), PrimaryExperimentNoticeCodeLengthRule(max_length=120), PrimaryExperimentNoticeAllowedNotesRule(allowed=["capped", "primary", "adaptive"])],
    )


@dataclass
class PrimaryExperimentNoticeView:
    """How screens and exports show a primary experiment notice."""

    code: str
    name_text: str
    created_at: str
    approved: str
    notes: str
    status_label: str


def to_primary_experiment_notice_view(item: PrimaryExperimentNotice) -> PrimaryExperimentNoticeView:
    return PrimaryExperimentNoticeView(
        code=item.code,
        name_text=truncate(item.name, 120),
        created_at=str(item.created_at),
        approved=f"{item.approved}",
        notes=truncate(item.notes, 120),
        status_label=f"{item.status}".upper(),
    )


def to_primary_experiment_notice_views(items: list[PrimaryExperimentNotice]) -> list[PrimaryExperimentNoticeView]:
    views: list[PrimaryExperimentNoticeView] = []
    for item in items:
        views.append(to_primary_experiment_notice_view(item))
    return views


def sum_primary_experiment_notice_view(view: PrimaryExperimentNoticeView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


def primary_experiment_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_primary_experiment_notice(score: float) -> str:
    """Names the band a primary experiment notice score falls in."""
    if score < 62.8:
        return "elevated"
    if score < 65.0:
        return "medium"
    return "critical"


def primary_experiment_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63436.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63436.0:
            break
        spent += amount
        accepted += 1
    return accepted
