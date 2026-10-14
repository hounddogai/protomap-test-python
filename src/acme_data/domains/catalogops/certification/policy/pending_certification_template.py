"""Pending certification templates: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingCertificationTemplateStatus(StrEnum):
    """Where a pending certification template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingCertificationTemplate:
    """One pending certification template, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    batch_size: int
    contact_email: str
    sample_rate: float
    watermark: int
    category: str
    weight: float
    owner_team: str
    status: PendingCertificationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCertificationTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingCertificationTemplateStatus) -> bool:
        match self.status:
            case PendingCertificationTemplateStatus.PROPOSED:
                return next_ == PendingCertificationTemplateStatus.WITHDRAWN
            case PendingCertificationTemplateStatus.APPROVED:
                return next_ == PendingCertificationTemplateStatus.REJECTED or next_ == PendingCertificationTemplateStatus.WITHDRAWN
            case PendingCertificationTemplateStatus.REJECTED:
                return next_ == PendingCertificationTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingCertificationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending certification template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.watermark) - self.sample_rate, 2)

    def copy(self) -> PendingCertificationTemplate:
        return PendingCertificationTemplate(
            code=self.code,
            title=self.title,
            locale=self.locale,
            batch_size=self.batch_size,
            contact_email=self.contact_email,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            category=self.category,
            weight=self.weight,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_certification_template(code: str, title: str) -> PendingCertificationTemplate:
    """Starts a pending certification template in status proposed."""
    return PendingCertificationTemplate(
        code=code,
        title=title,
        locale="",
        batch_size=0,
        contact_email="",
        sample_rate=0.0,
        watermark=0,
        category="",
        weight=0.0,
        owner_team="",
        status=PendingCertificationTemplateStatus.PROPOSED,
    )


class PendingCertificationTemplateRule(Protocol):
    """A rule a pending certification template must pass. Check returns its problems, or none."""

    def check(self, item: PendingCertificationTemplate) -> list[str]: ...


@dataclass
class PendingCertificationTemplateRequiredTitleRule:
    message: str

    def check(self, item: PendingCertificationTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCertificationTemplateRequiredCodeRule:
    message: str

    def check(self, item: PendingCertificationTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCertificationTemplateRequiredLocaleRule:
    message: str

    def check(self, item: PendingCertificationTemplate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCertificationTemplateTitleLengthRule:
    max_length: int

    def check(self, item: PendingCertificationTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCertificationTemplateValidator:
    """Runs every rule of a pending certification template."""

    rules: list[PendingCertificationTemplateRule]

    def validate(self, item: PendingCertificationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCertificationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCertificationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_certification_template_validator() -> PendingCertificationTemplateValidator:
    return PendingCertificationTemplateValidator(
        rules=[PendingCertificationTemplateRequiredTitleRule(message="pending certification template needs a value"), PendingCertificationTemplateRequiredCodeRule(message="pending certification template needs a value"), PendingCertificationTemplateRequiredLocaleRule(message="pending certification template needs this field"), PendingCertificationTemplateTitleLengthRule(max_length=120)],
    )


def pending_certification_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_certification_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-certification-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_pending_certification_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
