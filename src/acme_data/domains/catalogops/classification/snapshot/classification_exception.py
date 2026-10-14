"""Classification exceptions: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.notice.legacy_tag_policy_schedule import LegacyTagPolicySchedule
from acme_data.domains.catalogops.tag_policy.notice.tag_policy_notice import normalize_tag_policy_notice_code
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ClassificationExceptionStatus(StrEnum):
    """Where a classification exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ClassificationException:
    """The record of a classification exception and its current status."""

    code: str
    name: str
    row_count: int
    source: str
    description: str
    phone: str
    owner_team: str
    batch_size: int
    reviewer: str
    status: ClassificationExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ClassificationExceptionStatus) -> bool:
        match self.status:
            case ClassificationExceptionStatus.DRAFT:
                return next_ == ClassificationExceptionStatus.ACTIVE or next_ == ClassificationExceptionStatus.SUSPENDED
            case ClassificationExceptionStatus.PENDING:
                return next_ == ClassificationExceptionStatus.SUSPENDED
            case ClassificationExceptionStatus.ACTIVE:
                match next_:
                    case ClassificationExceptionStatus.SUSPENDED:
                        return True
                return False
            case ClassificationExceptionStatus.SUSPENDED:
                match next_:
                    case ClassificationExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.row_count) + float(self.batch_size), 2)

    def copy(self) -> ClassificationException:
        return ClassificationException(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            source=self.source,
            description=self.description,
            phone=self.phone,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_classification_exception(code: str, name: str) -> ClassificationException:
    """Starts a classification exception in status draft."""
    return ClassificationException(
        code=code,
        name=name,
        row_count=0,
        source="",
        description="",
        phone="",
        owner_team="",
        batch_size=0,
        reviewer="",
        status=ClassificationExceptionStatus.DRAFT,
    )


class ClassificationExceptionRule(Protocol):
    """A rule a classification exception must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationException) -> list[str]: ...


@dataclass
class ClassificationExceptionRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationException) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationExceptionSourceLengthRule:
    max_length: int

    def check(self, item: ClassificationException) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationExceptionDescriptionLengthRule:
    max_length: int

    def check(self, item: ClassificationException) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationExceptionAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ClassificationException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is unknown"]
        return []


@dataclass
class ClassificationExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationExceptionRequiredSourceRule:
    message: str

    def check(self, item: ClassificationException) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationExceptionValidator:
    """Runs every rule of a classification exception."""

    rules: list[ClassificationExceptionRule]

    def validate(self, item: ClassificationException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_exception_validator() -> ClassificationExceptionValidator:
    return ClassificationExceptionValidator(
        rules=[ClassificationExceptionRowCountRangeRule(min=80, max=3600), ClassificationExceptionSourceLengthRule(max_length=80), ClassificationExceptionDescriptionLengthRule(max_length=80), ClassificationExceptionAllowedSourceRule(allowed=["regional", "batched", "pending"]), ClassificationExceptionCodePrefixRule(prefix="REF"), ClassificationExceptionRequiredSourceRule(message="classification exception needs a value")],
    )


def classification_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classification_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_legacy_tag_policy_schedules_for_exception(items: list[LegacyTagPolicySchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_classification_exceptions_from_schedule(
    items: list[LegacyTagPolicySchedule],
) -> list[ClassificationException]:
    out: list[ClassificationException] = []
    for item in items:
        derived = new_classification_exception(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_classification_exception(item: ClassificationException) -> str:
    return normalize_tag_policy_notice_code(item.code)
