"""Global guardrail overrides: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.allocation.global_guardrail_allocation import (
    GlobalGuardrailAllocation,
)
from acme_data.domains.experimentation.guardrail.allocation.tiered_guardrail_allocation import (
    tiered_guardrail_allocation_bucket,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalGuardrailOverrideStatus(StrEnum):
    """Where a global guardrail override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalGuardrailOverride:
    """A global guardrail override as the guardrail team keeps it."""

    code: str
    label: str
    ends_at: int
    attributes: dict[str, str]
    active: bool
    pinned: bool
    partition: str
    description: str
    timezone: str
    status: GlobalGuardrailOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGuardrailOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalGuardrailOverrideStatus) -> bool:
        match self.status:
            case GlobalGuardrailOverrideStatus.PLANNED:
                return next_ == GlobalGuardrailOverrideStatus.SCHEDULED or next_ == GlobalGuardrailOverrideStatus.IN_PROGRESS
            case GlobalGuardrailOverrideStatus.SCHEDULED:
                match next_:
                    case GlobalGuardrailOverrideStatus.IN_PROGRESS | GlobalGuardrailOverrideStatus.COMPLETED:
                        return True
                return False
            case GlobalGuardrailOverrideStatus.IN_PROGRESS:
                match next_:
                    case GlobalGuardrailOverrideStatus.COMPLETED:
                        return True
                return False
            case GlobalGuardrailOverrideStatus.COMPLETED:
                match next_:
                    case GlobalGuardrailOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalGuardrailOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global guardrail override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> GlobalGuardrailOverride:
        return GlobalGuardrailOverride(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            attributes=self.attributes,
            active=self.active,
            pinned=self.pinned,
            partition=self.partition,
            description=self.description,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_guardrail_override(code: str, label: str) -> GlobalGuardrailOverride:
    """Starts a global guardrail override in status planned."""
    return GlobalGuardrailOverride(
        code=code,
        label=label,
        ends_at=0,
        attributes={},
        active=False,
        pinned=False,
        partition="",
        description="",
        timezone="",
        status=GlobalGuardrailOverrideStatus.PLANNED,
    )


class GlobalGuardrailOverrideRule(Protocol):
    """A rule a global guardrail override must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGuardrailOverride) -> list[str]: ...


@dataclass
class GlobalGuardrailOverrideAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: GlobalGuardrailOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is inconsistent"]
        return []


@dataclass
class GlobalGuardrailOverrideRequiredPartitionRule:
    message: str

    def check(self, item: GlobalGuardrailOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGuardrailOverrideLabelLengthRule:
    max_length: int

    def check(self, item: GlobalGuardrailOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGuardrailOverrideValidator:
    """Runs every rule of a global guardrail override."""

    rules: list[GlobalGuardrailOverrideRule]

    def validate(self, item: GlobalGuardrailOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalGuardrailOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGuardrailOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_guardrail_override_validator() -> GlobalGuardrailOverrideValidator:
    return GlobalGuardrailOverrideValidator(
        rules=[GlobalGuardrailOverrideAllowedPartitionRule(allowed=["strict", "capped"]), GlobalGuardrailOverrideRequiredPartitionRule(message="global guardrail override needs a value"), GlobalGuardrailOverrideLabelLengthRule(max_length=86400)],
    )


class GlobalGuardrailOverrideModifier(Protocol):
    """One step of the global guardrail override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGuardrailOverride, value: float) -> float: ...


@dataclass
class FlaggedGlobalGuardrailOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalGuardrailOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalGuardrailOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalGuardrailOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalGuardrailOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalGuardrailOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalGuardrailOverrideEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: GlobalGuardrailOverride, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumGlobalGuardrailOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalGuardrailOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlobalGuardrailOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalGuardrailOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalGuardrailOverrideEngine:
    """Runs the global guardrail override steps in order and keeps a trace of each."""

    steps: list[GlobalGuardrailOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalGuardrailOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalGuardrailOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_guardrail_override_engine(flags: Registry) -> GlobalGuardrailOverrideEngine:
    return GlobalGuardrailOverrideEngine(
        steps=[FlaggedGlobalGuardrailOverrideAdjuster(flags=flags, flag="global-guardrail-override-scheduled", percent=-3.5), CapGlobalGuardrailOverrideAdjuster(cap=26010.0), PercentGlobalGuardrailOverrideAdjuster(percent=-17.1), GlobalGuardrailOverrideEndsAtOffsetAdjuster(weight=0.93), MinimumGlobalGuardrailOverrideAdjuster(minimum=7.8), RoundingGlobalGuardrailOverrideAdjuster(step=1.0)],
        trace=[],
        floor=3.3,
        ceiling=6590.2,
    )


def normalize_global_guardrail_override_code(code: str) -> str:
    """Puts a global guardrail override code in its canonical GGO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GGO-"):
        return clean
    return f"GGO-{clean.replace(' ', '-')}"


def global_guardrail_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_guardrail_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-guardrail-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def global_guardrail_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_global_guardrail_allocations_for_override(items: list[GlobalGuardrailAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_global_guardrail_overrides_from_allocation(
    items: list[GlobalGuardrailAllocation],
) -> list[GlobalGuardrailOverride]:
    out: list[GlobalGuardrailOverride] = []
    for item in items:
        derived = new_global_guardrail_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_global_guardrail_override(item: GlobalGuardrailOverride) -> str:
    return tiered_guardrail_allocation_bucket(item.measured_value())
