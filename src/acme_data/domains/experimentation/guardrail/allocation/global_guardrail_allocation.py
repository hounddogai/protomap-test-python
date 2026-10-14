"""Global guardrail allocations: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class GlobalGuardrailAllocationStatus(StrEnum):
    """Where a global guardrail allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalGuardrailAllocation:
    """The record of a global guardrail allocation and its current status."""

    code: str
    label: str
    sample_rate: float
    country: str
    source: str
    attempts: int
    batch_size: int
    status: GlobalGuardrailAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGuardrailAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalGuardrailAllocationStatus) -> bool:
        match self.status:
            case GlobalGuardrailAllocationStatus.PLANNED:
                match next_:
                    case GlobalGuardrailAllocationStatus.SCHEDULED | GlobalGuardrailAllocationStatus.COMPLETED:
                        return True
                return False
            case GlobalGuardrailAllocationStatus.SCHEDULED:
                return next_ == GlobalGuardrailAllocationStatus.IN_PROGRESS
            case GlobalGuardrailAllocationStatus.IN_PROGRESS:
                match next_:
                    case GlobalGuardrailAllocationStatus.COMPLETED | GlobalGuardrailAllocationStatus.CANCELLED:
                        return True
                return False
            case GlobalGuardrailAllocationStatus.COMPLETED:
                return next_ == GlobalGuardrailAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalGuardrailAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global guardrail allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_volume(self) -> float:
        return round(self.sample_rate * float(self.attempts), 2)

    def copy(self) -> GlobalGuardrailAllocation:
        return GlobalGuardrailAllocation(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            country=self.country,
            source=self.source,
            attempts=self.attempts,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_guardrail_allocation(code: str, label: str) -> GlobalGuardrailAllocation:
    """Starts a global guardrail allocation in status planned."""
    return GlobalGuardrailAllocation(
        code=code,
        label=label,
        sample_rate=0.0,
        country="",
        source="",
        attempts=0,
        batch_size=0,
        status=GlobalGuardrailAllocationStatus.PLANNED,
    )


class GlobalGuardrailAllocationRule(Protocol):
    """A rule a global guardrail allocation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGuardrailAllocation) -> list[str]: ...


@dataclass
class GlobalGuardrailAllocationRequiredCodeRule:
    message: str

    def check(self, item: GlobalGuardrailAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGuardrailAllocationSourceLengthRule:
    max_length: int

    def check(self, item: GlobalGuardrailAllocation) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGuardrailAllocationCountryLengthRule:
    max_length: int

    def check(self, item: GlobalGuardrailAllocation) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGuardrailAllocationCodePrefixRule:
    prefix: str

    def check(self, item: GlobalGuardrailAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalGuardrailAllocationCodeLengthRule:
    max_length: int

    def check(self, item: GlobalGuardrailAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGuardrailAllocationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GlobalGuardrailAllocation) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class GlobalGuardrailAllocationValidator:
    """Runs every rule of a global guardrail allocation."""

    rules: list[GlobalGuardrailAllocationRule]

    def validate(self, item: GlobalGuardrailAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalGuardrailAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGuardrailAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_guardrail_allocation_validator() -> GlobalGuardrailAllocationValidator:
    return GlobalGuardrailAllocationValidator(
        rules=[GlobalGuardrailAllocationRequiredCodeRule(message="global guardrail allocation needs this field"), GlobalGuardrailAllocationSourceLengthRule(max_length=64), GlobalGuardrailAllocationCountryLengthRule(max_length=86400), GlobalGuardrailAllocationCodePrefixRule(prefix="X"), GlobalGuardrailAllocationCodeLengthRule(max_length=86400), GlobalGuardrailAllocationBatchSizeRangeRule(min=255, max=1000)],
    )


@dataclass
class GlobalGuardrailAllocationView:
    """How screens and exports show a global guardrail allocation."""

    code: str
    label: str
    sample_rate: str
    country: str
    source_text: str
    attempts: str
    batch_size_text: str
    status_label: str


def to_global_guardrail_allocation_view(item: GlobalGuardrailAllocation) -> GlobalGuardrailAllocationView:
    return GlobalGuardrailAllocationView(
        code=item.code,
        label=item.label,
        sample_rate=format(item.sample_rate, ".2f"),
        country=item.country,
        source_text=item.source,
        attempts=str(item.attempts),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_global_guardrail_allocation_views(
    items: list[GlobalGuardrailAllocation],
) -> list[GlobalGuardrailAllocationView]:
    views: list[GlobalGuardrailAllocationView] = []
    for item in items:
        views.append(to_global_guardrail_allocation_view(item))
    return views


def sum_global_guardrail_allocation_view(view: GlobalGuardrailAllocationView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_attempts = int(view.attempts)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_sample_rate + float(parsed_attempts) + float(parsed_batch_size)


def global_guardrail_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_guardrail_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
