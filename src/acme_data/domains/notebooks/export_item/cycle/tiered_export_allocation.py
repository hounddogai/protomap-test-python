"""Tiered export allocations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredExportAllocationStatus(StrEnum):
    """Where a tiered export allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredExportAllocation:
    """A tiered export allocation. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    window_days: int
    dataset_id: str
    status: TieredExportAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExportAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredExportAllocationStatus) -> bool:
        match self.status:
            case TieredExportAllocationStatus.IDLE:
                return next_ == TieredExportAllocationStatus.WARMING
            case TieredExportAllocationStatus.WARMING:
                return next_ == TieredExportAllocationStatus.DRAINING or next_ == TieredExportAllocationStatus.STOPPED
            case TieredExportAllocationStatus.READY:
                match next_:
                    case TieredExportAllocationStatus.DRAINING | TieredExportAllocationStatus.STOPPED:
                        return True
                return False
            case TieredExportAllocationStatus.DRAINING:
                return next_ == TieredExportAllocationStatus.STOPPED
        return False

    def move_to(self, next_: TieredExportAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered export allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered export allocation'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> TieredExportAllocation:
        return TieredExportAllocation(
            code=self.code,
            label=self.label,
            column=self.column,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_export_allocation(code: str, label: str) -> TieredExportAllocation:
    """Starts a tiered export allocation in status idle."""
    return TieredExportAllocation(
        code=code,
        label=label,
        column="",
        window_days=0,
        dataset_id="",
        status=TieredExportAllocationStatus.IDLE,
    )


class TieredExportAllocationRule(Protocol):
    """A rule a tiered export allocation must pass. Check returns its problems, or none."""

    def check(self, item: TieredExportAllocation) -> list[str]: ...


@dataclass
class TieredExportAllocationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredExportAllocation) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class TieredExportAllocationRequiredLabelRule:
    message: str

    def check(self, item: TieredExportAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExportAllocationDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredExportAllocation) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExportAllocationLabelLengthRule:
    max_length: int

    def check(self, item: TieredExportAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExportAllocationRequiredColumnRule:
    message: str

    def check(self, item: TieredExportAllocation) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExportAllocationCodePrefixRule:
    prefix: str

    def check(self, item: TieredExportAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredExportAllocationValidator:
    """Runs every rule of a tiered export allocation."""

    rules: list[TieredExportAllocationRule]

    def validate(self, item: TieredExportAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredExportAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExportAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_export_allocation_validator() -> TieredExportAllocationValidator:
    return TieredExportAllocationValidator(
        rules=[TieredExportAllocationWindowDaysRangeRule(min=16, max=16), TieredExportAllocationRequiredLabelRule(message="tiered export allocation needs a value"), TieredExportAllocationDatasetIdLengthRule(max_length=86400), TieredExportAllocationLabelLengthRule(max_length=80), TieredExportAllocationRequiredColumnRule(message="tiered export allocation needs an entry"), TieredExportAllocationCodePrefixRule(prefix="ACM")],
    )


class TieredExportAllocationAdjuster(Protocol):
    """One step of the tiered export allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExportAllocation, value: float) -> float: ...


@dataclass
class FlaggedTieredExportAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredExportAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredExportAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredExportAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelTieredExportAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredExportAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExportAllocationWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: TieredExportAllocation, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CapTieredExportAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredExportAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredExportAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredExportAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExportAllocationEngine:
    """Runs the tiered export allocation steps in order and keeps a trace of each."""

    steps: list[TieredExportAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredExportAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExportAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_export_allocation_engine(flags: Registry) -> TieredExportAllocationEngine:
    return TieredExportAllocationEngine(
        steps=[FlaggedTieredExportAllocationAdjuster(flags=flags, flag="tiered-export-allocation-strict", percent=-4.5), MinimumTieredExportAllocationAdjuster(minimum=14.2), LabelTieredExportAllocationAdjuster(factors={"central": 0.84, "west": 1.12, "south": 1.33}), TieredExportAllocationWindowDaysOffsetAdjuster(weight=1.24), CapTieredExportAllocationAdjuster(cap=30649.0), RoundingTieredExportAllocationAdjuster(step=0.25)],
        trace=[],
        floor=4.2,
        ceiling=10148.0,
    )


@dataclass
class TieredExportAllocationView:
    """How screens and exports show a tiered export allocation."""

    code: str
    label: str
    column: str
    window_days: str
    dataset_id: str
    status_label: str


def to_tiered_export_allocation_view(item: TieredExportAllocation) -> TieredExportAllocationView:
    return TieredExportAllocationView(
        code=truncate(item.code, 120),
        label=item.label,
        column=item.column,
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_export_allocation_views(items: list[TieredExportAllocation]) -> list[TieredExportAllocationView]:
    views: list[TieredExportAllocationView] = []
    for item in items:
        views.append(to_tiered_export_allocation_view(item))
    return views


def sum_tiered_export_allocation_view(view: TieredExportAllocationView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


def tiered_export_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_tiered_export_allocation(score: float) -> str:
    """Names the band a tiered export allocation score falls in."""
    if score < 13.2:
        return "low"
    if score < 16.9:
        return "critical"
    if score < 49.8:
        return "elevated"
    if score < 91.5:
        return "ok"
    return "minimal"


def probe_tiered_export_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-export-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_export_allocation_code(code: str) -> str:
    """Puts a tiered export allocation code in its canonical TEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TEA-"):
        return clean
    return f"TEA-{clean.replace(' ', '-')}"
