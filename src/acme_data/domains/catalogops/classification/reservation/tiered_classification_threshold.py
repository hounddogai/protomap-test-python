"""Tiered classification thresholds: the record, its validation rules, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.profile.batched_glossary_term_profile import (
    BatchedGlossaryTermProfile,
)
from acme_data.domains.catalogops.glossary_term.profile.lenient_glossary_term_target import (
    normalize_lenient_glossary_term_target_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredClassificationThresholdStatus(StrEnum):
    """Where a tiered classification threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredClassificationThreshold:
    """A tiered classification threshold. Its code is unique within a tenant."""

    code: str
    label: str
    phone: str
    quantity: int
    bytes_scanned: int
    freshness_hours: int
    sample_rate: float
    dataset_id: str
    description: str
    external_ref: str
    status: TieredClassificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredClassificationThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredClassificationThresholdStatus) -> bool:
        match self.status:
            case TieredClassificationThresholdStatus.IDLE:
                match next_:
                    case TieredClassificationThresholdStatus.DRAINING | TieredClassificationThresholdStatus.STOPPED:
                        return True
                return False
            case TieredClassificationThresholdStatus.WARMING:
                match next_:
                    case TieredClassificationThresholdStatus.DRAINING | TieredClassificationThresholdStatus.STOPPED:
                        return True
                return False
            case TieredClassificationThresholdStatus.READY:
                return next_ == TieredClassificationThresholdStatus.STOPPED
            case TieredClassificationThresholdStatus.DRAINING:
                return next_ == TieredClassificationThresholdStatus.STOPPED
        return False

    def move_to(self, next_: TieredClassificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered classification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) - float(self.quantity), 2)

    def copy(self) -> TieredClassificationThreshold:
        return TieredClassificationThreshold(
            code=self.code,
            label=self.label,
            phone=self.phone,
            quantity=self.quantity,
            bytes_scanned=self.bytes_scanned,
            freshness_hours=self.freshness_hours,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            description=self.description,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_classification_threshold(code: str, label: str) -> TieredClassificationThreshold:
    """Starts a tiered classification threshold in status idle."""
    return TieredClassificationThreshold(
        code=code,
        label=label,
        phone="",
        quantity=0,
        bytes_scanned=0,
        freshness_hours=0,
        sample_rate=0.0,
        dataset_id="",
        description="",
        external_ref="",
        status=TieredClassificationThresholdStatus.IDLE,
    )


class TieredClassificationThresholdRule(Protocol):
    """A rule a tiered classification threshold must pass. Check returns its problems, or none."""

    def check(self, item: TieredClassificationThreshold) -> list[str]: ...


@dataclass
class TieredClassificationThresholdAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: TieredClassificationThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is above maximum"]
        return []


@dataclass
class TieredClassificationThresholdRequiredCodeRule:
    message: str

    def check(self, item: TieredClassificationThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredClassificationThresholdSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredClassificationThreshold) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredClassificationThresholdBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredClassificationThreshold) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredClassificationThresholdCodePrefixRule:
    prefix: str

    def check(self, item: TieredClassificationThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredClassificationThresholdRequiredPhoneRule:
    message: str

    def check(self, item: TieredClassificationThreshold) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredClassificationThresholdValidator:
    """Runs every rule of a tiered classification threshold."""

    rules: list[TieredClassificationThresholdRule]

    def validate(self, item: TieredClassificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredClassificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredClassificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_classification_threshold_validator() -> TieredClassificationThresholdValidator:
    return TieredClassificationThresholdValidator(
        rules=[TieredClassificationThresholdAllowedDatasetIdRule(allowed=[]), TieredClassificationThresholdRequiredCodeRule(message="tiered classification threshold needs an entry"), TieredClassificationThresholdSampleRateRangeRule(min=2.9, max=651.1), TieredClassificationThresholdBytesScannedRangeRule(min=32, max=120), TieredClassificationThresholdCodePrefixRule(prefix="OPS"), TieredClassificationThresholdRequiredPhoneRule(message="tiered classification threshold needs an entry")],
    )


@dataclass
class TieredClassificationThresholdReport:
    """Totals of tiered classification thresholds by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_tiered_classification_threshold_report(
    title: str,
    items: list[TieredClassificationThreshold],
    clock: Clock,
) -> TieredClassificationThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TieredClassificationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tiered_classification_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-classification-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_classification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_classification_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_batched_glossary_term_profiles_for_threshold(
    items: list[BatchedGlossaryTermProfile],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_tiered_classification_thresholds_from_profile(
    items: list[BatchedGlossaryTermProfile],
) -> list[TieredClassificationThreshold]:
    out: list[TieredClassificationThreshold] = []
    for item in items:
        derived = new_tiered_classification_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_tiered_classification_threshold(item: TieredClassificationThreshold) -> str:
    return normalize_lenient_glossary_term_target_code(item.code)
