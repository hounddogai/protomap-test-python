"""Cell run policies: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CellRunPolicyStatus(StrEnum):
    """Where a cell run policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CellRunPolicy:
    """A cell run policy. Its code is unique within a tenant."""

    code: str
    label: str
    channel: str
    sample_rate: float
    contact_email: str
    rate: float
    ratio: float
    budget: float
    attributes: dict[str, str]
    accuracy: float
    status: CellRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CellRunPolicyStatus) -> bool:
        match self.status:
            case CellRunPolicyStatus.DRAFT:
                match next_:
                    case CellRunPolicyStatus.CLOSED:
                        return True
                return False
            case CellRunPolicyStatus.PENDING:
                match next_:
                    case CellRunPolicyStatus.SUSPENDED | CellRunPolicyStatus.CLOSED:
                        return True
                return False
            case CellRunPolicyStatus.ACTIVE:
                return next_ == CellRunPolicyStatus.SUSPENDED or next_ == CellRunPolicyStatus.CLOSED
            case CellRunPolicyStatus.SUSPENDED:
                return next_ == CellRunPolicyStatus.CLOSED
        return False

    def move_to(self, next_: CellRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'cell run policy'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.ratio + self.sample_rate, 2)

    def copy(self) -> CellRunPolicy:
        return CellRunPolicy(
            code=self.code,
            label=self.label,
            channel=self.channel,
            sample_rate=self.sample_rate,
            contact_email=self.contact_email,
            rate=self.rate,
            ratio=self.ratio,
            budget=self.budget,
            attributes=self.attributes,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_policy(code: str, label: str) -> CellRunPolicy:
    """Starts a cell run policy in status draft."""
    return CellRunPolicy(
        code=code,
        label=label,
        channel="",
        sample_rate=0.0,
        contact_email="",
        rate=0.0,
        ratio=0.0,
        budget=0.0,
        attributes={},
        accuracy=0.0,
        status=CellRunPolicyStatus.DRAFT,
    )


class CellRunPolicyRule(Protocol):
    """A rule a cell run policy must pass. Check returns its problems, or none."""

    def check(self, item: CellRunPolicy) -> list[str]: ...


@dataclass
class CellRunPolicyContactEmailLengthRule:
    max_length: int

    def check(self, item: CellRunPolicy) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunPolicyRequiredLabelRule:
    message: str

    def check(self, item: CellRunPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunPolicyRequiredChannelRule:
    message: str

    def check(self, item: CellRunPolicy) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunPolicyRatioRangeRule:
    min: float
    max: float

    def check(self, item: CellRunPolicy) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class CellRunPolicyRateRangeRule:
    min: float
    max: float

    def check(self, item: CellRunPolicy) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CellRunPolicyValidator:
    """Runs every rule of a cell run policy."""

    rules: list[CellRunPolicyRule]

    def validate(self, item: CellRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_policy_validator() -> CellRunPolicyValidator:
    return CellRunPolicyValidator(
        rules=[CellRunPolicyContactEmailLengthRule(max_length=32), CellRunPolicyRequiredLabelRule(message="cell run policy needs this field"), CellRunPolicyRequiredChannelRule(message="cell run policy needs this field"), CellRunPolicyRatioRangeRule(min=8.7, max=4038.2), CellRunPolicyRateRangeRule(min=5.0, max=610.2)],
    )


def cell_run_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def cell_run_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31954.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31954.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_cell_run_policy_code(code: str) -> str:
    """Puts a cell run policy code in its canonical CRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRP-"):
        return clean
    return f"CRP-{clean.replace(' ', '-')}"


def probe_cell_run_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
