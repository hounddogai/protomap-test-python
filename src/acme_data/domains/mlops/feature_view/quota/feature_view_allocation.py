"""Feature view allocations: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewAllocationStatus(StrEnum):
    """Where a feature view allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FeatureViewAllocation:
    """The record of a feature view allocation and its current status."""

    code: str
    label: str
    reviewer: str
    dataset_id: str
    pinned: bool
    quantity: int
    status: FeatureViewAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FeatureViewAllocationStatus) -> bool:
        match self.status:
            case FeatureViewAllocationStatus.PROPOSED:
                return next_ == FeatureViewAllocationStatus.WITHDRAWN
            case FeatureViewAllocationStatus.APPROVED:
                return next_ == FeatureViewAllocationStatus.REJECTED or next_ == FeatureViewAllocationStatus.WITHDRAWN
            case FeatureViewAllocationStatus.REJECTED:
                return next_ == FeatureViewAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: FeatureViewAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'feature view allocation'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> FeatureViewAllocation:
        return FeatureViewAllocation(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            dataset_id=self.dataset_id,
            pinned=self.pinned,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_allocation(code: str, label: str) -> FeatureViewAllocation:
    """Starts a feature view allocation in status proposed."""
    return FeatureViewAllocation(
        code=code,
        label=label,
        reviewer="",
        dataset_id="",
        pinned=False,
        quantity=0,
        status=FeatureViewAllocationStatus.PROPOSED,
    )


class FeatureViewAllocationRule(Protocol):
    """A rule a feature view allocation must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewAllocation) -> list[str]: ...


@dataclass
class FeatureViewAllocationRequiredDatasetIdRule:
    message: str

    def check(self, item: FeatureViewAllocation) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewAllocationCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewAllocationRequiredLabelRule:
    message: str

    def check(self, item: FeatureViewAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewAllocationDatasetIdLengthRule:
    max_length: int

    def check(self, item: FeatureViewAllocation) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewAllocationQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewAllocation) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewAllocationRequiredReviewerRule:
    message: str

    def check(self, item: FeatureViewAllocation) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewAllocationValidator:
    """Runs every rule of a feature view allocation."""

    rules: list[FeatureViewAllocationRule]

    def validate(self, item: FeatureViewAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_allocation_validator() -> FeatureViewAllocationValidator:
    return FeatureViewAllocationValidator(
        rules=[FeatureViewAllocationRequiredDatasetIdRule(message="feature view allocation needs this field"), FeatureViewAllocationCodePrefixRule(prefix="ACM"), FeatureViewAllocationRequiredLabelRule(message="feature view allocation needs a value"), FeatureViewAllocationDatasetIdLengthRule(max_length=86400), FeatureViewAllocationQuantityRangeRule(min=80, max=3600), FeatureViewAllocationRequiredReviewerRule(message="feature view allocation needs an entry")],
    )


@dataclass
class FeatureViewAllocationView:
    """How screens and exports show a feature view allocation."""

    code_text: str
    label: str
    reviewer: str
    dataset_id: str
    pinned: str
    quantity_text: str
    status_label: str


def to_feature_view_allocation_view(item: FeatureViewAllocation) -> FeatureViewAllocationView:
    return FeatureViewAllocationView(
        code_text=item.code,
        label=item.label,
        reviewer=item.reviewer,
        dataset_id=item.dataset_id,
        pinned=f"{item.pinned}",
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_allocation_views(items: list[FeatureViewAllocation]) -> list[FeatureViewAllocationView]:
    views: list[FeatureViewAllocationView] = []
    for item in items:
        views.append(to_feature_view_allocation_view(item))
    return views


def sum_feature_view_allocation_view(view: FeatureViewAllocationView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class FeatureViewAllocationReport:
    """Totals of feature view allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_feature_view_allocation_report(
    title: str,
    items: list[FeatureViewAllocation],
    clock: Clock,
) -> FeatureViewAllocationReport:
    groups: dict[str, list[FeatureViewAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FeatureViewAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_feature_view_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def feature_view_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
