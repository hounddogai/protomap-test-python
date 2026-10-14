"""Manual consent agreements: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualConsentAgreementStatus(StrEnum):
    """Where a manual consent agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualConsentAgreement:
    """One manual consent agreement, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    currency: str
    partition: str
    sequence: int
    status: ManualConsentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsentAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualConsentAgreementStatus) -> bool:
        match self.status:
            case ManualConsentAgreementStatus.NEW:
                match next_:
                    case ManualConsentAgreementStatus.QUEUED | ManualConsentAgreementStatus.DONE:
                        return True
                return False
            case ManualConsentAgreementStatus.QUEUED:
                return next_ == ManualConsentAgreementStatus.RUNNING
            case ManualConsentAgreementStatus.RUNNING:
                match next_:
                    case ManualConsentAgreementStatus.DONE:
                        return True
                return False
            case ManualConsentAgreementStatus.DONE:
                match next_:
                    case ManualConsentAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consent agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> ManualConsentAgreement:
        return ManualConsentAgreement(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            currency=self.currency,
            partition=self.partition,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_consent_agreement(code: str, title: str) -> ManualConsentAgreement:
    """Starts a manual consent agreement in status new."""
    return ManualConsentAgreement(
        code=code,
        title=title,
        reviewer="",
        currency="",
        partition="",
        sequence=0,
        status=ManualConsentAgreementStatus.NEW,
    )


class ManualConsentAgreementRule(Protocol):
    """A rule a manual consent agreement must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsentAgreement) -> list[str]: ...


@dataclass
class ManualConsentAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ManualConsentAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentAgreementAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ManualConsentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is missing"]
        return []


@dataclass
class ManualConsentAgreementRequiredCurrencyRule:
    message: str

    def check(self, item: ManualConsentAgreement) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentAgreementCurrencyLengthRule:
    max_length: int

    def check(self, item: ManualConsentAgreement) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ManualConsentAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConsentAgreementSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsentAgreement) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ManualConsentAgreementValidator:
    """Runs every rule of a manual consent agreement."""

    rules: list[ManualConsentAgreementRule]

    def validate(self, item: ManualConsentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consent_agreement_validator() -> ManualConsentAgreementValidator:
    return ManualConsentAgreementValidator(
        rules=[ManualConsentAgreementCodeLengthRule(max_length=86400), ManualConsentAgreementAllowedPartitionRule(allowed=[]), ManualConsentAgreementRequiredCurrencyRule(message="manual consent agreement needs a value"), ManualConsentAgreementCurrencyLengthRule(max_length=80), ManualConsentAgreementCodePrefixRule(prefix="ACM"), ManualConsentAgreementSequenceRangeRule(min=1000, max=3600)],
    )


@dataclass
class ManualConsentAgreementView:
    """How screens and exports show a manual consent agreement."""

    code_text: str
    title: str
    reviewer: str
    currency: str
    partition_text: str
    sequence: str
    status_label: str


def to_manual_consent_agreement_view(item: ManualConsentAgreement) -> ManualConsentAgreementView:
    return ManualConsentAgreementView(
        code_text=truncate(item.code, 64),
        title=item.title,
        reviewer=item.reviewer,
        currency=item.currency,
        partition_text=item.partition,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_manual_consent_agreement_views(items: list[ManualConsentAgreement]) -> list[ManualConsentAgreementView]:
    views: list[ManualConsentAgreementView] = []
    for item in items:
        views.append(to_manual_consent_agreement_view(item))
    return views


def sum_manual_consent_agreement_view(view: ManualConsentAgreementView) -> float:
    parsed_sequence = int(view.sequence)
    return float(parsed_sequence)


def normalize_manual_consent_agreement_code(code: str) -> str:
    """Puts a manual consent agreement code in its canonical MCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCA-"):
        return clean
    return f"MCA-{clean.replace(' ', '-')}"


def manual_consent_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_manual_consent_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-consent-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
