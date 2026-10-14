"""Rollback requests: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollbackRequestStatus(StrEnum):
    """Where a rollback request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackRequest:
    """A rollback request. Its code is unique within a tenant."""

    code: str
    name: str
    priority: int
    pinned: bool
    notes: str
    window_days: int
    currency: str
    unit: str
    drift: float
    locale: str
    status: RollbackRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackRequestStatus) -> bool:
        match self.status:
            case RollbackRequestStatus.PROPOSED:
                return next_ == RollbackRequestStatus.REJECTED
            case RollbackRequestStatus.APPROVED:
                match next_:
                    case RollbackRequestStatus.REJECTED:
                        return True
                return False
            case RollbackRequestStatus.REJECTED:
                match next_:
                    case RollbackRequestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_load(self) -> float:
        return round(float(self.priority) - float(self.window_days), 2)

    def copy(self) -> RollbackRequest:
        return RollbackRequest(
            code=self.code,
            name=self.name,
            priority=self.priority,
            pinned=self.pinned,
            notes=self.notes,
            window_days=self.window_days,
            currency=self.currency,
            unit=self.unit,
            drift=self.drift,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rollback_request(code: str, name: str) -> RollbackRequest:
    """Starts a rollback request in status proposed."""
    return RollbackRequest(
        code=code,
        name=name,
        priority=0,
        pinned=False,
        notes="",
        window_days=0,
        currency="",
        unit="",
        drift=0.0,
        locale="",
        status=RollbackRequestStatus.PROPOSED,
    )


class RollbackRequestRule(Protocol):
    """A rule a rollback request must pass. Check returns its problems, or none."""

    def check(self, item: RollbackRequest) -> list[str]: ...


@dataclass
class RollbackRequestRequiredCodeRule:
    message: str

    def check(self, item: RollbackRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackRequestNameLengthRule:
    max_length: int

    def check(self, item: RollbackRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackRequestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollbackRequest) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RollbackRequestPinnedGuardRule:
    limit: int

    def check(self, item: RollbackRequest) -> list[str]:
        if item.pinned and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RollbackRequestValidator:
    """Runs every rule of a rollback request."""

    rules: list[RollbackRequestRule]

    def validate(self, item: RollbackRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_request_validator() -> RollbackRequestValidator:
    return RollbackRequestValidator(
        rules=[RollbackRequestRequiredCodeRule(message="rollback request needs this field"), RollbackRequestNameLengthRule(max_length=1000), RollbackRequestWindowDaysRangeRule(min=80, max=1000), RollbackRequestPinnedGuardRule(limit=255)],
    )


@dataclass
class RollbackRequestView:
    """How screens and exports show a rollback request."""

    code: str
    name: str
    priority_text: str
    pinned: str
    notes: str
    window_days: str
    currency: str
    unit: str
    drift: str
    locale_text: str
    status_label: str


def to_rollback_request_view(item: RollbackRequest) -> RollbackRequestView:
    return RollbackRequestView(
        code=truncate(item.code, 120),
        name=item.name,
        priority_text=str(item.priority),
        pinned=f"{item.pinned}",
        notes=item.notes,
        window_days=str(item.window_days),
        currency=truncate(item.currency, 64),
        unit=truncate(item.unit, 64),
        drift=format(item.drift, ".2f"),
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_request_views(items: list[RollbackRequest]) -> list[RollbackRequestView]:
    views: list[RollbackRequestView] = []
    for item in items:
        views.append(to_rollback_request_view(item))
    return views


def sum_rollback_request_view(view: RollbackRequestView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift)
    return float(parsed_priority) + float(parsed_window_days) + parsed_drift


def classify_rollback_request(score: float) -> str:
    """Names the band a rollback request score falls in."""
    if score < 23.1:
        return "watch"
    if score < 24.6:
        return "high"
    if score < 33.6:
        return "critical"
    if score < 53.8:
        return "low"
    return "ok"


def rollback_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
