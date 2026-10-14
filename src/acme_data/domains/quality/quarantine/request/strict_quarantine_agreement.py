"""Strict quarantine agreements: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictQuarantineAgreementStatus(StrEnum):
    """Where a strict quarantine agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictQuarantineAgreement:
    """The record of a strict quarantine agreement and its current status."""

    code: str
    name: str
    floor_value: float
    attributes: dict[str, str]
    model_id: str
    status: StrictQuarantineAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQuarantineAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictQuarantineAgreementStatus) -> bool:
        match self.status:
            case StrictQuarantineAgreementStatus.OPEN:
                match next_:
                    case StrictQuarantineAgreementStatus.IN_REVIEW | StrictQuarantineAgreementStatus.RESOLVED:
                        return True
                return False
            case StrictQuarantineAgreementStatus.IN_REVIEW:
                match next_:
                    case StrictQuarantineAgreementStatus.REOPENED | StrictQuarantineAgreementStatus.ARCHIVED:
                        return True
                return False
            case StrictQuarantineAgreementStatus.RESOLVED:
                match next_:
                    case StrictQuarantineAgreementStatus.ARCHIVED:
                        return True
                return False
            case StrictQuarantineAgreementStatus.REOPENED:
                return next_ == StrictQuarantineAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictQuarantineAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict quarantine agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> StrictQuarantineAgreement:
        return StrictQuarantineAgreement(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            attributes=self.attributes,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_quarantine_agreement(code: str, name: str) -> StrictQuarantineAgreement:
    """Starts a strict quarantine agreement in status open."""
    return StrictQuarantineAgreement(
        code=code,
        name=name,
        floor_value=0.0,
        attributes={},
        model_id="",
        status=StrictQuarantineAgreementStatus.OPEN,
    )


class StrictQuarantineAgreementRule(Protocol):
    """A rule a strict quarantine agreement must pass. Check returns its problems, or none."""

    def check(self, item: StrictQuarantineAgreement) -> list[str]: ...


@dataclass
class StrictQuarantineAgreementModelIdLengthRule:
    max_length: int

    def check(self, item: StrictQuarantineAgreement) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQuarantineAgreementCodeLengthRule:
    max_length: int

    def check(self, item: StrictQuarantineAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQuarantineAgreementRequiredNameRule:
    message: str

    def check(self, item: StrictQuarantineAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQuarantineAgreementAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: StrictQuarantineAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is too long"]
        return []


@dataclass
class StrictQuarantineAgreementValidator:
    """Runs every rule of a strict quarantine agreement."""

    rules: list[StrictQuarantineAgreementRule]

    def validate(self, item: StrictQuarantineAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictQuarantineAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQuarantineAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_quarantine_agreement_validator() -> StrictQuarantineAgreementValidator:
    return StrictQuarantineAgreementValidator(
        rules=[StrictQuarantineAgreementModelIdLengthRule(max_length=86400), StrictQuarantineAgreementCodeLengthRule(max_length=120), StrictQuarantineAgreementRequiredNameRule(message="strict quarantine agreement needs an entry"), StrictQuarantineAgreementAllowedModelIdRule(allowed=["tiered"])],
    )


@dataclass
class StrictQuarantineAgreementView:
    """How screens and exports show a strict quarantine agreement."""

    code_text: str
    name: str
    floor_value_text: str
    model_id: str
    status_label: str


def to_strict_quarantine_agreement_view(item: StrictQuarantineAgreement) -> StrictQuarantineAgreementView:
    return StrictQuarantineAgreementView(
        code_text=truncate(item.code, 40),
        name=item.name,
        floor_value_text=format(item.floor_value, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_strict_quarantine_agreement_views(
    items: list[StrictQuarantineAgreement],
) -> list[StrictQuarantineAgreementView]:
    views: list[StrictQuarantineAgreementView] = []
    for item in items:
        views.append(to_strict_quarantine_agreement_view(item))
    return views


def sum_strict_quarantine_agreement_view(view: StrictQuarantineAgreementView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    return parsed_floor_value


def normalize_strict_quarantine_agreement_code(code: str) -> str:
    """Puts a strict quarantine agreement code in its canonical SQA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQA-"):
        return clean
    return f"SQA-{clean.replace(' ', '-')}"


def probe_strict_quarantine_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-quarantine-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_quarantine_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
