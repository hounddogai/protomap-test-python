"""Strict partition plan digests: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictPartitionPlanDigestStatus(StrEnum):
    """Where a strict partition plan digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictPartitionPlanDigest:
    """A strict partition plan digest. Its code is unique within a tenant."""

    code: str
    name: str
    column: str
    ratio: float
    discount: float
    phone: str
    unit: str
    pinned: bool
    status: StrictPartitionPlanDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictPartitionPlanDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictPartitionPlanDigestStatus) -> bool:
        match self.status:
            case StrictPartitionPlanDigestStatus.IDLE:
                return next_ == StrictPartitionPlanDigestStatus.WARMING or next_ == StrictPartitionPlanDigestStatus.DRAINING
            case StrictPartitionPlanDigestStatus.WARMING:
                match next_:
                    case StrictPartitionPlanDigestStatus.DRAINING | StrictPartitionPlanDigestStatus.STOPPED:
                        return True
                return False
            case StrictPartitionPlanDigestStatus.READY:
                match next_:
                    case StrictPartitionPlanDigestStatus.STOPPED:
                        return True
                return False
            case StrictPartitionPlanDigestStatus.DRAINING:
                return next_ == StrictPartitionPlanDigestStatus.STOPPED
        return False

    def move_to(self, next_: StrictPartitionPlanDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict partition plan digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(self.discount * self.ratio, 2)

    def copy(self) -> StrictPartitionPlanDigest:
        return StrictPartitionPlanDigest(
            code=self.code,
            name=self.name,
            column=self.column,
            ratio=self.ratio,
            discount=self.discount,
            phone=self.phone,
            unit=self.unit,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_partition_plan_digest(code: str, name: str) -> StrictPartitionPlanDigest:
    """Starts a strict partition plan digest in status idle."""
    return StrictPartitionPlanDigest(
        code=code,
        name=name,
        column="",
        ratio=0.0,
        discount=0.0,
        phone="",
        unit="",
        pinned=False,
        status=StrictPartitionPlanDigestStatus.IDLE,
    )


class StrictPartitionPlanDigestRule(Protocol):
    """A rule a strict partition plan digest must pass. Check returns its problems, or none."""

    def check(self, item: StrictPartitionPlanDigest) -> list[str]: ...


@dataclass
class StrictPartitionPlanDigestAllowedUnitRule:
    allowed: list[str]

    def check(self, item: StrictPartitionPlanDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is too long"]
        return []


@dataclass
class StrictPartitionPlanDigestCodeLengthRule:
    max_length: int

    def check(self, item: StrictPartitionPlanDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPartitionPlanDigestRequiredCodeRule:
    message: str

    def check(self, item: StrictPartitionPlanDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictPartitionPlanDigestColumnLengthRule:
    max_length: int

    def check(self, item: StrictPartitionPlanDigest) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPartitionPlanDigestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StrictPartitionPlanDigest) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictPartitionPlanDigestValidator:
    """Runs every rule of a strict partition plan digest."""

    rules: list[StrictPartitionPlanDigestRule]

    def validate(self, item: StrictPartitionPlanDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictPartitionPlanDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictPartitionPlanDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_partition_plan_digest_validator() -> StrictPartitionPlanDigestValidator:
    return StrictPartitionPlanDigestValidator(
        rules=[StrictPartitionPlanDigestAllowedUnitRule(allowed=[]), StrictPartitionPlanDigestCodeLengthRule(max_length=1000), StrictPartitionPlanDigestRequiredCodeRule(message="strict partition plan digest needs a value"), StrictPartitionPlanDigestColumnLengthRule(max_length=3600), StrictPartitionPlanDigestDiscountRangeRule(min=9.8, max=2099.8)],
    )


@dataclass
class StrictPartitionPlanDigestView:
    """How screens and exports show a strict partition plan digest."""

    code: str
    name: str
    column: str
    ratio_text: str
    discount: str
    phone_text: str
    unit: str
    pinned_text: str
    status_label: str


def to_strict_partition_plan_digest_view(item: StrictPartitionPlanDigest) -> StrictPartitionPlanDigestView:
    return StrictPartitionPlanDigestView(
        code=item.code,
        name=truncate(item.name, 64),
        column=item.column,
        ratio_text=format(item.ratio, ".2f"),
        discount=format(item.discount, ".2f"),
        phone_text=item.phone,
        unit=item.unit,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_partition_plan_digest_views(
    items: list[StrictPartitionPlanDigest],
) -> list[StrictPartitionPlanDigestView]:
    views: list[StrictPartitionPlanDigestView] = []
    for item in items:
        views.append(to_strict_partition_plan_digest_view(item))
    return views


def sum_strict_partition_plan_digest_view(view: StrictPartitionPlanDigestView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_discount = float(view.discount)
    return parsed_ratio + parsed_discount


def probe_strict_partition_plan_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-partition-plan-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_strict_partition_plan_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_partition_plan_digest_code(code: str) -> str:
    """Puts a strict partition plan digest code in its canonical SPPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPPD-"):
        return clean
    return f"SPPD-{clean.replace(' ', '-')}"


def strict_partition_plan_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9222.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9222.0:
            break
        spent += amount
        accepted += 1
    return accepted
