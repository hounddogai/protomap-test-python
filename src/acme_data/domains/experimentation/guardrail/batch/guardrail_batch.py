"""Guardrail batches: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_digest.batched_experiment_group import (
    batched_experiment_group_weight,
)
from acme_data.domains.experimentation.experiment.experiment_digest.experiment_schedule import ExperimentSchedule
from acme_data.domains.experimentation.variant.threshold.fallback_variant_threshold import (
    FallbackVariantThreshold,
    fallback_variant_threshold_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GuardrailBatchStatus(StrEnum):
    """Where a guardrail batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GuardrailBatch:
    """A guardrail batch as the guardrail team keeps it."""

    code: str
    name: str
    expires_at: int
    batch_size: int
    maximum: float
    sample_rate: float
    created_at: int
    owner_team: str
    weight: float
    contact_email: str
    status: GuardrailBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GuardrailBatchStatus) -> bool:
        match self.status:
            case GuardrailBatchStatus.DRAFT:
                match next_:
                    case GuardrailBatchStatus.ACTIVE | GuardrailBatchStatus.SUSPENDED:
                        return True
                return False
            case GuardrailBatchStatus.PENDING:
                match next_:
                    case GuardrailBatchStatus.SUSPENDED | GuardrailBatchStatus.CLOSED:
                        return True
                return False
            case GuardrailBatchStatus.ACTIVE:
                return next_ == GuardrailBatchStatus.SUSPENDED
            case GuardrailBatchStatus.SUSPENDED:
                return next_ == GuardrailBatchStatus.CLOSED
        return False

    def move_to(self, next_: GuardrailBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'guardrail batch'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.sample_rate + self.maximum, 2)

    def copy(self) -> GuardrailBatch:
        return GuardrailBatch(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            batch_size=self.batch_size,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            created_at=self.created_at,
            owner_team=self.owner_team,
            weight=self.weight,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_guardrail_batch(code: str, name: str) -> GuardrailBatch:
    """Starts a guardrail batch in status draft."""
    return GuardrailBatch(
        code=code,
        name=name,
        expires_at=0,
        batch_size=0,
        maximum=0.0,
        sample_rate=0.0,
        created_at=0,
        owner_team="",
        weight=0.0,
        contact_email="",
        status=GuardrailBatchStatus.DRAFT,
    )


class GuardrailBatchRule(Protocol):
    """A rule a guardrail batch must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailBatch) -> list[str]: ...


@dataclass
class GuardrailBatchSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailBatch) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class GuardrailBatchMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailBatch) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailBatchBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailBatch) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class GuardrailBatchRequiredContactEmailRule:
    message: str

    def check(self, item: GuardrailBatch) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailBatchAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: GuardrailBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is missing"]
        return []


@dataclass
class GuardrailBatchCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailBatchValidator:
    """Runs every rule of a guardrail batch."""

    rules: list[GuardrailBatchRule]

    def validate(self, item: GuardrailBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_batch_validator() -> GuardrailBatchValidator:
    return GuardrailBatchValidator(
        rules=[GuardrailBatchSampleRateRangeRule(min=1.7, max=1875.3), GuardrailBatchMaximumRangeRule(min=8.7, max=1750.9), GuardrailBatchBatchSizeRangeRule(min=80, max=86400), GuardrailBatchRequiredContactEmailRule(message="guardrail batch needs a value"), GuardrailBatchAllowedContactEmailRule(allowed=["rolling", "legacy", "global"]), GuardrailBatchCodePrefixRule(prefix="ACM")],
    )


class GuardrailBatchFactor(Protocol):
    """One step of the guardrail batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailBatch, value: float) -> float: ...


@dataclass
class FlaggedGuardrailBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailBatchWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: GuardrailBatch, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingGuardrailBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GuardrailBatchEngine:
    """Runs the guardrail batch steps in order and keeps a trace of each."""

    steps: list[GuardrailBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GuardrailBatch) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[GuardrailBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_guardrail_batch_engine(flags: Registry) -> GuardrailBatchEngine:
    return GuardrailBatchEngine(
        steps=[FlaggedGuardrailBatchAdjuster(flags=flags, flag="guardrail-batch-tiered", percent=9.9), GuardrailBatchWeightOffsetAdjuster(weight=1.16), RoundingGuardrailBatchAdjuster(step=0.5)],
        trace=[],
        floor=4.2,
        ceiling=56735.3,
    )


@dataclass
class GuardrailBatchView:
    """How screens and exports show a guardrail batch."""

    code_text: str
    name_text: str
    expires_at: str
    batch_size_text: str
    maximum: str
    sample_rate: str
    created_at: str
    owner_team: str
    weight_text: str
    contact_email: str
    status_label: str


def to_guardrail_batch_view(item: GuardrailBatch) -> GuardrailBatchView:
    return GuardrailBatchView(
        code_text=truncate(item.code, 64),
        name_text=truncate(item.name, 120),
        expires_at=str(item.expires_at),
        batch_size_text=str(item.batch_size),
        maximum=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        created_at=str(item.created_at),
        owner_team=item.owner_team,
        weight_text=format(item.weight, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_batch_views(items: list[GuardrailBatch]) -> list[GuardrailBatchView]:
    views: list[GuardrailBatchView] = []
    for item in items:
        views.append(to_guardrail_batch_view(item))
    return views


def sum_guardrail_batch_view(view: GuardrailBatchView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_batch_size = int(view.batch_size_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_expires_at) + float(parsed_batch_size) + parsed_maximum


def normalize_guardrail_batch_code(code: str) -> str:
    """Puts a guardrail batch code in its canonical GB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GB-"):
        return clean
    return f"GB-{clean.replace(' ', '-')}"


def merge_guardrail_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_experiment_schedules_for_batch(items: list[ExperimentSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_guardrail_batches_from_schedule(items: list[ExperimentSchedule]) -> list[GuardrailBatch]:
    out: list[GuardrailBatch] = []
    for item in items:
        derived = new_guardrail_batch(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_guardrail_batch(item: GuardrailBatch) -> float:
    return batched_experiment_group_weight(9, True)


def summarize_fallback_variant_thresholds_for_batch(items: list[FallbackVariantThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_guardrail_batches_from_threshold(items: list[FallbackVariantThreshold]) -> list[GuardrailBatch]:
    out: list[GuardrailBatch] = []
    for item in items:
        derived = new_guardrail_batch(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_guardrail_batch(item: GuardrailBatch) -> str:
    return fallback_variant_threshold_bucket(item.projected_volume())
