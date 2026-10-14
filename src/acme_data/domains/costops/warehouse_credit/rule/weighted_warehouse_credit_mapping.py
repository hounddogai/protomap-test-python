"""Weighted warehouse credit mappings: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedWarehouseCreditMappingStatus(StrEnum):
    """Where a weighted warehouse credit mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedWarehouseCreditMapping:
    """One weighted warehouse credit mapping, with what the planners need to act on it."""

    code: str
    label: str
    amount: float
    external_ref: str
    priority: int
    unit: str
    status: WeightedWarehouseCreditMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedWarehouseCreditMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedWarehouseCreditMappingStatus) -> bool:
        match self.status:
            case WeightedWarehouseCreditMappingStatus.PROPOSED:
                return next_ == WeightedWarehouseCreditMappingStatus.APPROVED or next_ == WeightedWarehouseCreditMappingStatus.REJECTED
            case WeightedWarehouseCreditMappingStatus.APPROVED:
                return next_ == WeightedWarehouseCreditMappingStatus.WITHDRAWN
            case WeightedWarehouseCreditMappingStatus.REJECTED:
                return next_ == WeightedWarehouseCreditMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedWarehouseCreditMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted warehouse credit mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.amount + float(self.priority), 2)

    def copy(self) -> WeightedWarehouseCreditMapping:
        return WeightedWarehouseCreditMapping(
            code=self.code,
            label=self.label,
            amount=self.amount,
            external_ref=self.external_ref,
            priority=self.priority,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_warehouse_credit_mapping(code: str, label: str) -> WeightedWarehouseCreditMapping:
    """Starts a weighted warehouse credit mapping in status proposed."""
    return WeightedWarehouseCreditMapping(
        code=code,
        label=label,
        amount=0.0,
        external_ref="",
        priority=0,
        unit="",
        status=WeightedWarehouseCreditMappingStatus.PROPOSED,
    )


class WeightedWarehouseCreditMappingRule(Protocol):
    """A rule a weighted warehouse credit mapping must pass. Check returns its problems, or none."""

    def check(self, item: WeightedWarehouseCreditMapping) -> list[str]: ...


@dataclass
class WeightedWarehouseCreditMappingRequiredLabelRule:
    message: str

    def check(self, item: WeightedWarehouseCreditMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedWarehouseCreditMappingRequiredCodeRule:
    message: str

    def check(self, item: WeightedWarehouseCreditMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedWarehouseCreditMappingCodeLengthRule:
    max_length: int

    def check(self, item: WeightedWarehouseCreditMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedWarehouseCreditMappingAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedWarehouseCreditMapping) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedWarehouseCreditMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedWarehouseCreditMapping) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedWarehouseCreditMappingCodePrefixRule:
    prefix: str

    def check(self, item: WeightedWarehouseCreditMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedWarehouseCreditMappingValidator:
    """Runs every rule of a weighted warehouse credit mapping."""

    rules: list[WeightedWarehouseCreditMappingRule]

    def validate(self, item: WeightedWarehouseCreditMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedWarehouseCreditMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedWarehouseCreditMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_warehouse_credit_mapping_validator() -> WeightedWarehouseCreditMappingValidator:
    return WeightedWarehouseCreditMappingValidator(
        rules=[WeightedWarehouseCreditMappingRequiredLabelRule(message="weighted warehouse credit mapping needs an entry"), WeightedWarehouseCreditMappingRequiredCodeRule(message="weighted warehouse credit mapping needs a value"), WeightedWarehouseCreditMappingCodeLengthRule(max_length=64), WeightedWarehouseCreditMappingAmountRangeRule(min=8.8, max=1835.3), WeightedWarehouseCreditMappingPriorityRangeRule(min=32, max=3600), WeightedWarehouseCreditMappingCodePrefixRule(prefix="REF")],
    )


def weighted_warehouse_credit_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def weighted_warehouse_credit_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
