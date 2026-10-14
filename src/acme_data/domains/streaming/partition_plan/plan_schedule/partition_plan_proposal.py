"""Partition plan proposals: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PartitionPlanProposalStatus(StrEnum):
    """Where a partition plan proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanProposal:
    """A partition plan proposal. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    discount: float
    cost: float
    watermark: int
    timezone: str
    label: str
    attributes: dict[str, str]
    approved: bool
    window_days: int
    status: PartitionPlanProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanProposalStatus) -> bool:
        match self.status:
            case PartitionPlanProposalStatus.PROPOSED:
                return next_ == PartitionPlanProposalStatus.WITHDRAWN
            case PartitionPlanProposalStatus.APPROVED:
                match next_:
                    case PartitionPlanProposalStatus.WITHDRAWN:
                        return True
                return False
            case PartitionPlanProposalStatus.REJECTED:
                match next_:
                    case PartitionPlanProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.cost * float(self.window_days), 2)

    def copy(self) -> PartitionPlanProposal:
        return PartitionPlanProposal(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            discount=self.discount,
            cost=self.cost,
            watermark=self.watermark,
            timezone=self.timezone,
            label=self.label,
            attributes=self.attributes,
            approved=self.approved,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_proposal(code: str, title: str) -> PartitionPlanProposal:
    """Starts a partition plan proposal in status proposed."""
    return PartitionPlanProposal(
        code=code,
        title=title,
        contact_email="",
        discount=0.0,
        cost=0.0,
        watermark=0,
        timezone="",
        label="",
        attributes={},
        approved=False,
        window_days=0,
        status=PartitionPlanProposalStatus.PROPOSED,
    )


class PartitionPlanProposalRule(Protocol):
    """A rule a partition plan proposal must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanProposal) -> list[str]: ...


@dataclass
class PartitionPlanProposalAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PartitionPlanProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class PartitionPlanProposalCostRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanProposal) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanProposalRequiredTimezoneRule:
    message: str

    def check(self, item: PartitionPlanProposal) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanProposalRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanProposalTimezoneLengthRule:
    max_length: int

    def check(self, item: PartitionPlanProposal) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanProposalValidator:
    """Runs every rule of a partition plan proposal."""

    rules: list[PartitionPlanProposalRule]

    def validate(self, item: PartitionPlanProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_proposal_validator() -> PartitionPlanProposalValidator:
    return PartitionPlanProposalValidator(
        rules=[PartitionPlanProposalAllowedLabelRule(allowed=[]), PartitionPlanProposalCostRangeRule(min=6.1, max=2772.4), PartitionPlanProposalRequiredTimezoneRule(message="partition plan proposal needs an entry"), PartitionPlanProposalRequiredTitleRule(message="partition plan proposal needs a value"), PartitionPlanProposalTimezoneLengthRule(max_length=255)],
    )


@dataclass
class PartitionPlanProposalView:
    """How screens and exports show a partition plan proposal."""

    code: str
    title_text: str
    contact_email: str
    discount: str
    cost_text: str
    watermark: str
    timezone_text: str
    label_text: str
    approved: str
    window_days: str
    status_label: str


def to_partition_plan_proposal_view(item: PartitionPlanProposal) -> PartitionPlanProposalView:
    return PartitionPlanProposalView(
        code=truncate(item.code, 40),
        title_text=item.title,
        contact_email=item.contact_email,
        discount=format(item.discount, ".2f"),
        cost_text=format(item.cost, ".2f"),
        watermark=str(item.watermark),
        timezone_text=truncate(item.timezone, 80),
        label_text=truncate(item.label, 40),
        approved=f"{item.approved}",
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_proposal_views(items: list[PartitionPlanProposal]) -> list[PartitionPlanProposalView]:
    views: list[PartitionPlanProposalView] = []
    for item in items:
        views.append(to_partition_plan_proposal_view(item))
    return views


def sum_partition_plan_proposal_view(view: PartitionPlanProposalView) -> float:
    parsed_discount = float(view.discount)
    parsed_cost = float(view.cost_text)
    parsed_watermark = int(view.watermark)
    return parsed_discount + parsed_cost + float(parsed_watermark)


def partition_plan_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def partition_plan_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_partition_plan_proposal_code(code: str) -> str:
    """Puts a partition plan proposal code in its canonical PPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPP-"):
        return clean
    return f"PPP-{clean.replace(' ', '-')}"
