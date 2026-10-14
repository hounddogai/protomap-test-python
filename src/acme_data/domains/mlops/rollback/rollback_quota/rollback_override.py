"""Rollback overrides: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.window.training_run_override import (
    TrainingRunOverride,
    training_run_override_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollbackOverrideStatus(StrEnum):
    """Where a rollback override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollbackOverride:
    """The record of a rollback override and its current status."""

    code: str
    label: str
    watermark: int
    owner_id: str
    job_id: str
    quantity: int
    external_ref: str
    duration_minutes: int
    maximum: float
    status: RollbackOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackOverrideStatus) -> bool:
        match self.status:
            case RollbackOverrideStatus.REQUESTED:
                return next_ == RollbackOverrideStatus.GRANTED or next_ == RollbackOverrideStatus.REVOKED
            case RollbackOverrideStatus.GRANTED:
                return next_ == RollbackOverrideStatus.REVOKED or next_ == RollbackOverrideStatus.EXPIRED
            case RollbackOverrideStatus.REVOKED:
                match next_:
                    case RollbackOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rollback override'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.duration_minutes) - float(self.watermark), 2)

    def copy(self) -> RollbackOverride:
        return RollbackOverride(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            owner_id=self.owner_id,
            job_id=self.job_id,
            quantity=self.quantity,
            external_ref=self.external_ref,
            duration_minutes=self.duration_minutes,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_override(code: str, label: str) -> RollbackOverride:
    """Starts a rollback override in status requested."""
    return RollbackOverride(
        code=code,
        label=label,
        watermark=0,
        owner_id="",
        job_id="",
        quantity=0,
        external_ref="",
        duration_minutes=0,
        maximum=0.0,
        status=RollbackOverrideStatus.REQUESTED,
    )


class RollbackOverrideRule(Protocol):
    """A rule a rollback override must pass. Check returns its problems, or none."""

    def check(self, item: RollbackOverride) -> list[str]: ...


@dataclass
class RollbackOverrideMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollbackOverride) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RollbackOverrideQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollbackOverride) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RollbackOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollbackOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RollbackOverrideLabelLengthRule:
    max_length: int

    def check(self, item: RollbackOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackOverrideCodeLengthRule:
    max_length: int

    def check(self, item: RollbackOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackOverrideValidator:
    """Runs every rule of a rollback override."""

    rules: list[RollbackOverrideRule]

    def validate(self, item: RollbackOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_override_validator() -> RollbackOverrideValidator:
    return RollbackOverrideValidator(
        rules=[RollbackOverrideMaximumRangeRule(min=4.5, max=216.5), RollbackOverrideQuantityRangeRule(min=64, max=120), RollbackOverrideAllowedCodeRule(allowed=["rolling", "scheduled", "pending"]), RollbackOverrideLabelLengthRule(max_length=80), RollbackOverrideCodeLengthRule(max_length=255)],
    )


class RollbackOverrideModifier(Protocol):
    """One step of the rollback override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackOverride, value: float) -> float: ...


@dataclass
class PercentRollbackOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollbackOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollbackOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollbackOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRollbackOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollbackOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollbackOverrideWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: RollbackOverride, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RollbackOverrideEngine:
    """Runs the rollback override steps in order and keeps a trace of each."""

    steps: list[RollbackOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollbackOverride) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rollback_override_engine(flags: Registry) -> RollbackOverrideEngine:
    return RollbackOverrideEngine(
        steps=[PercentRollbackOverrideAdjuster(percent=23.3), TieredRollbackOverrideAdjuster(bounds=[1995.0, 8810.0, 9642.0], rates=[1.14, 1.03, 1.09]), CapRollbackOverrideAdjuster(cap=19765.0), FlaggedRollbackOverrideAdjuster(flags=flags, flag="rollback-override-batched", percent=3.1), LabelRollbackOverrideAdjuster(factors={"north": 1.36, "south": 0.75}), RollbackOverrideWatermarkOffsetAdjuster(weight=1.58)],
        trace=[],
        floor=3.5,
        ceiling=15913.5,
    )


@dataclass
class RollbackOverrideView:
    """How screens and exports show a rollback override."""

    code_text: str
    label_text: str
    watermark: str
    owner_id: str
    job_id: str
    quantity: str
    external_ref: str
    duration_minutes: str
    maximum: str
    status_label: str


def to_rollback_override_view(item: RollbackOverride) -> RollbackOverrideView:
    return RollbackOverrideView(
        code_text=item.code,
        label_text=truncate(item.label, 40),
        watermark=str(item.watermark),
        owner_id=truncate(item.owner_id, 80),
        job_id=truncate(item.job_id, 40),
        quantity=str(item.quantity),
        external_ref=item.external_ref,
        duration_minutes=str(item.duration_minutes),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_override_views(items: list[RollbackOverride]) -> list[RollbackOverrideView]:
    views: list[RollbackOverrideView] = []
    for item in items:
        views.append(to_rollback_override_view(item))
    return views


def sum_rollback_override_view(view: RollbackOverrideView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_quantity = int(view.quantity)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_watermark) + float(parsed_quantity) + float(parsed_duration_minutes)


def rollback_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rollback_override(score: float) -> str:
    """Names the band a rollback override score falls in."""
    if score < 21.5:
        return "ok"
    if score < 45.7:
        return "low"
    if score < 80.5:
        return "elevated"
    return "high"


def merge_rollback_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rollback_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_training_run_overrides_for_override(items: list[TrainingRunOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_rollback_overrides_from_override(items: list[TrainingRunOverride]) -> list[RollbackOverride]:
    out: list[RollbackOverride] = []
    for item in items:
        derived = new_rollback_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_rollback_override(item: RollbackOverride) -> str:
    return training_run_override_bucket(item.effective_total())
