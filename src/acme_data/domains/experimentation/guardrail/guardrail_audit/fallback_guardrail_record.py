"""Fallback guardrail records: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackGuardrailRecordStatus(StrEnum):
    """Where a fallback guardrail record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackGuardrailRecord:
    """A fallback guardrail record. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    window_days: int
    threshold: float
    currency: str
    floor_value: float
    status: FallbackGuardrailRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGuardrailRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackGuardrailRecordStatus) -> bool:
        match self.status:
            case FallbackGuardrailRecordStatus.IDLE:
                return next_ == FallbackGuardrailRecordStatus.READY or next_ == FallbackGuardrailRecordStatus.DRAINING
            case FallbackGuardrailRecordStatus.WARMING:
                return next_ == FallbackGuardrailRecordStatus.DRAINING or next_ == FallbackGuardrailRecordStatus.STOPPED
            case FallbackGuardrailRecordStatus.READY:
                match next_:
                    case FallbackGuardrailRecordStatus.STOPPED:
                        return True
                return False
            case FallbackGuardrailRecordStatus.DRAINING:
                match next_:
                    case FallbackGuardrailRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackGuardrailRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback guardrail record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(float(self.window_days) - self.threshold, 2)

    def copy(self) -> FallbackGuardrailRecord:
        return FallbackGuardrailRecord(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            window_days=self.window_days,
            threshold=self.threshold,
            currency=self.currency,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_guardrail_record(code: str, label: str) -> FallbackGuardrailRecord:
    """Starts a fallback guardrail record in status idle."""
    return FallbackGuardrailRecord(
        code=code,
        label=label,
        checksum="",
        window_days=0,
        threshold=0.0,
        currency="",
        floor_value=0.0,
        status=FallbackGuardrailRecordStatus.IDLE,
    )


class FallbackGuardrailRecordRule(Protocol):
    """A rule a fallback guardrail record must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGuardrailRecord) -> list[str]: ...


@dataclass
class FallbackGuardrailRecordRequiredChecksumRule:
    message: str

    def check(self, item: FallbackGuardrailRecord) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailRecordChecksumLengthRule:
    max_length: int

    def check(self, item: FallbackGuardrailRecord) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGuardrailRecordRequiredCurrencyRule:
    message: str

    def check(self, item: FallbackGuardrailRecord) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailRecordValidator:
    """Runs every rule of a fallback guardrail record."""

    rules: list[FallbackGuardrailRecordRule]

    def validate(self, item: FallbackGuardrailRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackGuardrailRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGuardrailRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_guardrail_record_validator() -> FallbackGuardrailRecordValidator:
    return FallbackGuardrailRecordValidator(
        rules=[FallbackGuardrailRecordRequiredChecksumRule(message="fallback guardrail record needs an entry"), FallbackGuardrailRecordChecksumLengthRule(max_length=32), FallbackGuardrailRecordRequiredCurrencyRule(message="fallback guardrail record needs this field")],
    )


class FallbackGuardrailRecordAdjuster(Protocol):
    """One step of the fallback guardrail record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackGuardrailRecord, value: float) -> float: ...


@dataclass
class TieredFallbackGuardrailRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackGuardrailRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelFallbackGuardrailRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackGuardrailRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackGuardrailRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackGuardrailRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackGuardrailRecordEngine:
    """Runs the fallback guardrail record steps in order and keeps a trace of each."""

    steps: list[FallbackGuardrailRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackGuardrailRecord) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackGuardrailRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_guardrail_record_engine() -> FallbackGuardrailRecordEngine:
    return FallbackGuardrailRecordEngine(
        steps=[TieredFallbackGuardrailRecordAdjuster(bounds=[1410.0, 5182.0, 8388.0, 8486.0], rates=[1.17, 0.97, 1.18, 1.08]), LabelFallbackGuardrailRecordAdjuster(factors={"retail": 1.21}), RoundingFallbackGuardrailRecordAdjuster(step=1.0)],
        trace=[],
        floor=2.9,
        ceiling=61848.7,
    )


def fallback_guardrail_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91655.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91655.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_guardrail_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-guardrail-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_guardrail_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
