"""Notebook estimates: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class NotebookEstimateStatus(StrEnum):
    """Where a notebook estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class NotebookEstimate:
    """A notebook estimate as the notebook team keeps it."""

    code: str
    name: str
    description: str
    locale: str
    ceiling: float
    status: NotebookEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: NotebookEstimateStatus) -> bool:
        match self.status:
            case NotebookEstimateStatus.DRAFT:
                return next_ == NotebookEstimateStatus.CLOSED
            case NotebookEstimateStatus.PENDING:
                match next_:
                    case NotebookEstimateStatus.ACTIVE | NotebookEstimateStatus.SUSPENDED:
                        return True
                return False
            case NotebookEstimateStatus.ACTIVE:
                match next_:
                    case NotebookEstimateStatus.SUSPENDED | NotebookEstimateStatus.CLOSED:
                        return True
                return False
            case NotebookEstimateStatus.SUSPENDED:
                match next_:
                    case NotebookEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'notebook estimate'} {self.code}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> NotebookEstimate:
        return NotebookEstimate(
            code=self.code,
            name=self.name,
            description=self.description,
            locale=self.locale,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_notebook_estimate(code: str, name: str) -> NotebookEstimate:
    """Starts a notebook estimate in status draft."""
    return NotebookEstimate(
        code=code,
        name=name,
        description="",
        locale="",
        ceiling=0.0,
        status=NotebookEstimateStatus.DRAFT,
    )


class NotebookEstimateRule(Protocol):
    """A rule a notebook estimate must pass. Check returns its problems, or none."""

    def check(self, item: NotebookEstimate) -> list[str]: ...


@dataclass
class NotebookEstimateRequiredCodeRule:
    message: str

    def check(self, item: NotebookEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookEstimateRequiredNameRule:
    message: str

    def check(self, item: NotebookEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookEstimateRequiredLocaleRule:
    message: str

    def check(self, item: NotebookEstimate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookEstimateValidator:
    """Runs every rule of a notebook estimate."""

    rules: list[NotebookEstimateRule]

    def validate(self, item: NotebookEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_estimate_validator() -> NotebookEstimateValidator:
    return NotebookEstimateValidator(
        rules=[NotebookEstimateRequiredCodeRule(message="notebook estimate needs a value"), NotebookEstimateRequiredNameRule(message="notebook estimate needs a value"), NotebookEstimateRequiredLocaleRule(message="notebook estimate needs a value")],
    )


def notebook_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def notebook_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
