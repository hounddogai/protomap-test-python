"""Rolling exposure allocations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingExposureAllocationStatus(StrEnum):
    """Where a rolling exposure allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingExposureAllocation:
    """A rolling exposure allocation as the exposure team keeps it."""

    code: str
    label: str
    approved: bool
    ceiling: float
    batch_size: int
    revision: int
    status: RollingExposureAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExposureAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingExposureAllocationStatus) -> bool:
        match self.status:
            case RollingExposureAllocationStatus.PROPOSED:
                return next_ == RollingExposureAllocationStatus.APPROVED or next_ == RollingExposureAllocationStatus.REJECTED
            case RollingExposureAllocationStatus.APPROVED:
                return next_ == RollingExposureAllocationStatus.REJECTED
            case RollingExposureAllocationStatus.REJECTED:
                return next_ == RollingExposureAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingExposureAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling exposure allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.revision) - self.ceiling, 2)

    def copy(self) -> RollingExposureAllocation:
        return RollingExposureAllocation(
            code=self.code,
            label=self.label,
            approved=self.approved,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_exposure_allocation(code: str, label: str) -> RollingExposureAllocation:
    """Starts a rolling exposure allocation in status proposed."""
    return RollingExposureAllocation(
        code=code,
        label=label,
        approved=False,
        ceiling=0.0,
        batch_size=0,
        revision=0,
        status=RollingExposureAllocationStatus.PROPOSED,
    )


class RollingExposureAllocationRule(Protocol):
    """A rule a rolling exposure allocation must pass. Check returns its problems, or none."""

    def check(self, item: RollingExposureAllocation) -> list[str]: ...


@dataclass
class RollingExposureAllocationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollingExposureAllocation) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RollingExposureAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingExposureAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class RollingExposureAllocationRequiredCodeRule:
    message: str

    def check(self, item: RollingExposureAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureAllocationRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RollingExposureAllocation) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class RollingExposureAllocationRequiredLabelRule:
    message: str

    def check(self, item: RollingExposureAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureAllocationValidator:
    """Runs every rule of a rolling exposure allocation."""

    rules: list[RollingExposureAllocationRule]

    def validate(self, item: RollingExposureAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingExposureAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExposureAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_exposure_allocation_validator() -> RollingExposureAllocationValidator:
    return RollingExposureAllocationValidator(
        rules=[RollingExposureAllocationBatchSizeRangeRule(min=32, max=255), RollingExposureAllocationAllowedCodeRule(allowed=[]), RollingExposureAllocationRequiredCodeRule(message="rolling exposure allocation needs an entry"), RollingExposureAllocationRevisionRangeRule(min=64, max=80), RollingExposureAllocationRequiredLabelRule(message="rolling exposure allocation needs this field")],
    )


class RollingExposureAllocationAdjuster(Protocol):
    """One step of the rolling exposure allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExposureAllocation, value: float) -> float: ...


@dataclass
class FlaggedRollingExposureAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExposureAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingExposureAllocationBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: RollingExposureAllocation, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumRollingExposureAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingExposureAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingExposureAllocationEngine:
    """Runs the rolling exposure allocation steps in order and keeps a trace of each."""

    steps: list[RollingExposureAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingExposureAllocation) -> float:
        current = item.weighted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingExposureAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_exposure_allocation_engine(flags: Registry) -> RollingExposureAllocationEngine:
    return RollingExposureAllocationEngine(
        steps=[FlaggedRollingExposureAllocationAdjuster(flags=flags, flag="rolling-exposure-allocation-fallback", percent=-7.3), RollingExposureAllocationBatchSizeOffsetAdjuster(weight=1.12), MinimumRollingExposureAllocationAdjuster(minimum=22.2)],
        trace=[],
        floor=1.6,
        ceiling=56123.8,
    )


@dataclass
class RollingExposureAllocationView:
    """How screens and exports show a rolling exposure allocation."""

    code: str
    label_text: str
    approved_text: str
    ceiling_text: str
    batch_size_text: str
    revision: str
    status_label: str


def to_rolling_exposure_allocation_view(item: RollingExposureAllocation) -> RollingExposureAllocationView:
    return RollingExposureAllocationView(
        code=item.code,
        label_text=item.label,
        approved_text=f"{item.approved}",
        ceiling_text=format(item.ceiling, ".2f"),
        batch_size_text=str(item.batch_size),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_exposure_allocation_views(
    items: list[RollingExposureAllocation],
) -> list[RollingExposureAllocationView]:
    views: list[RollingExposureAllocationView] = []
    for item in items:
        views.append(to_rolling_exposure_allocation_view(item))
    return views


def sum_rolling_exposure_allocation_view(view: RollingExposureAllocationView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_batch_size = int(view.batch_size_text)
    parsed_revision = int(view.revision)
    return parsed_ceiling + float(parsed_batch_size) + float(parsed_revision)


def rolling_exposure_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def rolling_exposure_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46832.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46832.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_exposure_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
