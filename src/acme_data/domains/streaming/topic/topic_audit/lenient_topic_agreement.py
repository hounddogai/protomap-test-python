"""Lenient topic agreements: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_entry.capped_replay_entry import (
    CappedReplayEntry,
    capped_replay_entry_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LenientTopicAgreementStatus(StrEnum):
    """Where a lenient topic agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientTopicAgreement:
    """The record of a lenient topic agreement and its current status."""

    code: str
    label: str
    bytes_scanned: int
    active: bool
    row_count: int
    feature_name: str
    expires_at: int
    source: str
    status: LenientTopicAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientTopicAgreementStatus) -> bool:
        match self.status:
            case LenientTopicAgreementStatus.PROPOSED:
                return next_ == LenientTopicAgreementStatus.REJECTED
            case LenientTopicAgreementStatus.APPROVED:
                return next_ == LenientTopicAgreementStatus.REJECTED or next_ == LenientTopicAgreementStatus.WITHDRAWN
            case LenientTopicAgreementStatus.REJECTED:
                match next_:
                    case LenientTopicAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTopicAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'lenient topic agreement'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) * float(self.row_count), 2)

    def copy(self) -> LenientTopicAgreement:
        return LenientTopicAgreement(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            active=self.active,
            row_count=self.row_count,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_topic_agreement(code: str, label: str) -> LenientTopicAgreement:
    """Starts a lenient topic agreement in status proposed."""
    return LenientTopicAgreement(
        code=code,
        label=label,
        bytes_scanned=0,
        active=False,
        row_count=0,
        feature_name="",
        expires_at=0,
        source="",
        status=LenientTopicAgreementStatus.PROPOSED,
    )


class LenientTopicAgreementRule(Protocol):
    """A rule a lenient topic agreement must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicAgreement) -> list[str]: ...


@dataclass
class LenientTopicAgreementBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LenientTopicAgreement) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LenientTopicAgreementFeatureNameLengthRule:
    max_length: int

    def check(self, item: LenientTopicAgreement) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicAgreementCodePrefixRule:
    prefix: str

    def check(self, item: LenientTopicAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTopicAgreementRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientTopicAgreement) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientTopicAgreementRequiredLabelRule:
    message: str

    def check(self, item: LenientTopicAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicAgreementValidator:
    """Runs every rule of a lenient topic agreement."""

    rules: list[LenientTopicAgreementRule]

    def validate(self, item: LenientTopicAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientTopicAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_agreement_validator() -> LenientTopicAgreementValidator:
    return LenientTopicAgreementValidator(
        rules=[LenientTopicAgreementBytesScannedRangeRule(min=64, max=86400), LenientTopicAgreementFeatureNameLengthRule(max_length=1000), LenientTopicAgreementCodePrefixRule(prefix="ACM"), LenientTopicAgreementRowCountRangeRule(min=32, max=64), LenientTopicAgreementRequiredLabelRule(message="lenient topic agreement needs an entry")],
    )


class LenientTopicAgreementModifier(Protocol):
    """One step of the lenient topic agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientTopicAgreement, value: float) -> float: ...


@dataclass
class PercentLenientTopicAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientTopicAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientTopicAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientTopicAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientTopicAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientTopicAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientTopicAgreementEngine:
    """Runs the lenient topic agreement steps in order and keeps a trace of each."""

    steps: list[LenientTopicAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientTopicAgreement) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LenientTopicAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_topic_agreement_engine() -> LenientTopicAgreementEngine:
    return LenientTopicAgreementEngine(
        steps=[PercentLenientTopicAgreementAdjuster(percent=-19.3), RoundingLenientTopicAgreementAdjuster(step=0.25), MinimumLenientTopicAgreementAdjuster(minimum=22.0)],
        trace=[],
        floor=2.2,
        ceiling=56298.6,
    )


def merge_lenient_topic_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_topic_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_topic_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_capped_replay_entries_for_agreement(items: list[CappedReplayEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_lenient_topic_agreements_from_entry(items: list[CappedReplayEntry]) -> list[LenientTopicAgreement]:
    out: list[LenientTopicAgreement] = []
    for item in items:
        derived = new_lenient_topic_agreement(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_lenient_topic_agreement(item: LenientTopicAgreement) -> str:
    return capped_replay_entry_bucket(item.weighted_exposure())
