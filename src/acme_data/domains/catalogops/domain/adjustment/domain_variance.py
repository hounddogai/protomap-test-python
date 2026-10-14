"""Domain variances: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DomainVarianceStatus(StrEnum):
    """Where a domain variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainVariance:
    """A domain variance. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    ratio: float
    visible: bool
    summary: str
    model_id: str
    channel: str
    window_days: int
    status: DomainVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainVarianceStatus) -> bool:
        match self.status:
            case DomainVarianceStatus.PLANNED:
                match next_:
                    case DomainVarianceStatus.SCHEDULED | DomainVarianceStatus.IN_PROGRESS:
                        return True
                return False
            case DomainVarianceStatus.SCHEDULED:
                match next_:
                    case DomainVarianceStatus.IN_PROGRESS | DomainVarianceStatus.COMPLETED:
                        return True
                return False
            case DomainVarianceStatus.IN_PROGRESS:
                return next_ == DomainVarianceStatus.CANCELLED
            case DomainVarianceStatus.COMPLETED:
                match next_:
                    case DomainVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'domain variance'} {self.code}"

    def net_total(self) -> float:
        return round(self.ratio + float(self.window_days), 2)

    def copy(self) -> DomainVariance:
        return DomainVariance(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            ratio=self.ratio,
            visible=self.visible,
            summary=self.summary,
            model_id=self.model_id,
            channel=self.channel,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_domain_variance(code: str, title: str) -> DomainVariance:
    """Starts a domain variance in status planned."""
    return DomainVariance(
        code=code,
        title=title,
        owner_id="",
        ratio=0.0,
        visible=False,
        summary="",
        model_id="",
        channel="",
        window_days=0,
        status=DomainVarianceStatus.PLANNED,
    )


class DomainVarianceRule(Protocol):
    """A rule a domain variance must pass. Check returns its problems, or none."""

    def check(self, item: DomainVariance) -> list[str]: ...


@dataclass
class DomainVarianceCodeLengthRule:
    max_length: int

    def check(self, item: DomainVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainVarianceRequiredCodeRule:
    message: str

    def check(self, item: DomainVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainVarianceRequiredTitleRule:
    message: str

    def check(self, item: DomainVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainVarianceValidator:
    """Runs every rule of a domain variance."""

    rules: list[DomainVarianceRule]

    def validate(self, item: DomainVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_variance_validator() -> DomainVarianceValidator:
    return DomainVarianceValidator(
        rules=[DomainVarianceCodeLengthRule(max_length=3600), DomainVarianceRequiredCodeRule(message="domain variance needs this field"), DomainVarianceRequiredTitleRule(message="domain variance needs an entry")],
    )


def domain_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11465.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11465.0:
            break
        spent += amount
        accepted += 1
    return accepted


def domain_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_domain_variance_code(code: str) -> str:
    """Puts a domain variance code in its canonical DV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DV-"):
        return clean
    return f"DV-{clean.replace(' ', '-')}"
