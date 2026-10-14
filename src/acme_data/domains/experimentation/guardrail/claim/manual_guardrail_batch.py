"""Manual guardrail batches: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualGuardrailBatchStatus(StrEnum):
    """Where a manual guardrail batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualGuardrailBatch:
    """The record of a manual guardrail batch and its current status."""

    code: str
    label: str
    region: str
    contact_email: str
    unit: str
    phone: str
    approved: bool
    maximum: float
    status: ManualGuardrailBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualGuardrailBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualGuardrailBatchStatus) -> bool:
        match self.status:
            case ManualGuardrailBatchStatus.IDLE:
                return next_ == ManualGuardrailBatchStatus.STOPPED
            case ManualGuardrailBatchStatus.WARMING:
                return next_ == ManualGuardrailBatchStatus.STOPPED
            case ManualGuardrailBatchStatus.READY:
                return next_ == ManualGuardrailBatchStatus.DRAINING or next_ == ManualGuardrailBatchStatus.STOPPED
            case ManualGuardrailBatchStatus.DRAINING:
                return next_ == ManualGuardrailBatchStatus.STOPPED
        return False

    def move_to(self, next_: ManualGuardrailBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual guardrail batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> ManualGuardrailBatch:
        return ManualGuardrailBatch(
            code=self.code,
            label=self.label,
            region=self.region,
            contact_email=self.contact_email,
            unit=self.unit,
            phone=self.phone,
            approved=self.approved,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_guardrail_batch(code: str, label: str) -> ManualGuardrailBatch:
    """Starts a manual guardrail batch in status idle."""
    return ManualGuardrailBatch(
        code=code,
        label=label,
        region="",
        contact_email="",
        unit="",
        phone="",
        approved=False,
        maximum=0.0,
        status=ManualGuardrailBatchStatus.IDLE,
    )


class ManualGuardrailBatchRule(Protocol):
    """A rule a manual guardrail batch must pass. Check returns its problems, or none."""

    def check(self, item: ManualGuardrailBatch) -> list[str]: ...


@dataclass
class ManualGuardrailBatchRegionLengthRule:
    max_length: int

    def check(self, item: ManualGuardrailBatch) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualGuardrailBatchLabelLengthRule:
    max_length: int

    def check(self, item: ManualGuardrailBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualGuardrailBatchContactEmailLengthRule:
    max_length: int

    def check(self, item: ManualGuardrailBatch) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualGuardrailBatchValidator:
    """Runs every rule of a manual guardrail batch."""

    rules: list[ManualGuardrailBatchRule]

    def validate(self, item: ManualGuardrailBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualGuardrailBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualGuardrailBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_guardrail_batch_validator() -> ManualGuardrailBatchValidator:
    return ManualGuardrailBatchValidator(
        rules=[ManualGuardrailBatchRegionLengthRule(max_length=120), ManualGuardrailBatchLabelLengthRule(max_length=80), ManualGuardrailBatchContactEmailLengthRule(max_length=120)],
    )


class ManualGuardrailBatchStep(Protocol):
    """One step of the manual guardrail batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualGuardrailBatch, value: float) -> float: ...


@dataclass
class PercentManualGuardrailBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualGuardrailBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualGuardrailBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualGuardrailBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualGuardrailBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualGuardrailBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionManualGuardrailBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ManualGuardrailBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualGuardrailBatchEngine:
    """Runs the manual guardrail batch steps in order and keeps a trace of each."""

    steps: list[ManualGuardrailBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualGuardrailBatch) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualGuardrailBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_guardrail_batch_engine() -> ManualGuardrailBatchEngine:
    return ManualGuardrailBatchEngine(
        steps=[PercentManualGuardrailBatchAdjuster(percent=12.8), CapManualGuardrailBatchAdjuster(cap=18962.0), MinimumManualGuardrailBatchAdjuster(minimum=14.4), RegionManualGuardrailBatchAdjuster(factors={"online": 0.75, "east": 1.13})],
        trace=[],
        floor=3.2,
        ceiling=20745.4,
    )


def classify_manual_guardrail_batch(score: float) -> str:
    """Names the band a manual guardrail batch score falls in."""
    if score < 28.5:
        return "low"
    if score < 37.3:
        return "watch"
    if score < 71.7:
        return "minimal"
    return "high"


def probe_manual_guardrail_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-guardrail-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_guardrail_batch_code(code: str) -> str:
    """Puts a manual guardrail batch code in its canonical MGB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MGB-"):
        return clean
    return f"MGB-{clean.replace(' ', '-')}"
