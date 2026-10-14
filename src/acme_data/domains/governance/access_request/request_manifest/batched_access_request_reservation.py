"""Batched access request reservations: the record, its validation rules, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.policy.regional_masking_rule_assignment import (
    regional_masking_rule_assignment_bucket,
)
from acme_data.domains.governance.masking_rule.policy.strict_masking_rule_policy import StrictMaskingRulePolicy
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BatchedAccessRequestReservationStatus(StrEnum):
    """Where a batched access request reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedAccessRequestReservation:
    """A batched access request reservation. Its code is unique within a tenant."""

    code: str
    name: str
    country: str
    description: str
    revision: int
    tags: list[str]
    job_id: str
    status: BatchedAccessRequestReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAccessRequestReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedAccessRequestReservationStatus) -> bool:
        match self.status:
            case BatchedAccessRequestReservationStatus.DRAFT:
                return next_ == BatchedAccessRequestReservationStatus.ACTIVE or next_ == BatchedAccessRequestReservationStatus.SUSPENDED
            case BatchedAccessRequestReservationStatus.PENDING:
                return next_ == BatchedAccessRequestReservationStatus.CLOSED
            case BatchedAccessRequestReservationStatus.ACTIVE:
                match next_:
                    case BatchedAccessRequestReservationStatus.SUSPENDED | BatchedAccessRequestReservationStatus.CLOSED:
                        return True
                return False
            case BatchedAccessRequestReservationStatus.SUSPENDED:
                match next_:
                    case BatchedAccessRequestReservationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedAccessRequestReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched access request reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> BatchedAccessRequestReservation:
        return BatchedAccessRequestReservation(
            code=self.code,
            name=self.name,
            country=self.country,
            description=self.description,
            revision=self.revision,
            tags=self.tags,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_access_request_reservation(code: str, name: str) -> BatchedAccessRequestReservation:
    """Starts a batched access request reservation in status draft."""
    return BatchedAccessRequestReservation(
        code=code,
        name=name,
        country="",
        description="",
        revision=0,
        tags=[],
        job_id="",
        status=BatchedAccessRequestReservationStatus.DRAFT,
    )


class BatchedAccessRequestReservationRule(Protocol):
    """A rule a batched access request reservation must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAccessRequestReservation) -> list[str]: ...


@dataclass
class BatchedAccessRequestReservationCodePrefixRule:
    prefix: str

    def check(self, item: BatchedAccessRequestReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedAccessRequestReservationNameLengthRule:
    max_length: int

    def check(self, item: BatchedAccessRequestReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAccessRequestReservationRevisionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAccessRequestReservation) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class BatchedAccessRequestReservationRequiredNameRule:
    message: str

    def check(self, item: BatchedAccessRequestReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAccessRequestReservationValidator:
    """Runs every rule of a batched access request reservation."""

    rules: list[BatchedAccessRequestReservationRule]

    def validate(self, item: BatchedAccessRequestReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAccessRequestReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAccessRequestReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_access_request_reservation_validator() -> BatchedAccessRequestReservationValidator:
    return BatchedAccessRequestReservationValidator(
        rules=[BatchedAccessRequestReservationCodePrefixRule(prefix="OPS"), BatchedAccessRequestReservationNameLengthRule(max_length=64), BatchedAccessRequestReservationRevisionRangeRule(min=16, max=1000), BatchedAccessRequestReservationRequiredNameRule(message="batched access request reservation needs this field")],
    )


class BatchedAccessRequestReservationModifier(Protocol):
    """One step of the batched access request reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAccessRequestReservation, value: float) -> float: ...


@dataclass
class FlaggedBatchedAccessRequestReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedAccessRequestReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedAccessRequestReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedAccessRequestReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryBatchedAccessRequestReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: BatchedAccessRequestReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedAccessRequestReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedAccessRequestReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedAccessRequestReservationRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: BatchedAccessRequestReservation, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class MinimumBatchedAccessRequestReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedAccessRequestReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedAccessRequestReservationEngine:
    """Runs the batched access request reservation steps in order and keeps a trace of each."""

    steps: list[BatchedAccessRequestReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedAccessRequestReservation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedAccessRequestReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_access_request_reservation_engine(flags: Registry) -> BatchedAccessRequestReservationEngine:
    return BatchedAccessRequestReservationEngine(
        steps=[FlaggedBatchedAccessRequestReservationAdjuster(flags=flags, flag="batched-access-request-reservation-weighted", percent=-2.0), RoundingBatchedAccessRequestReservationAdjuster(step=1.0), CountryBatchedAccessRequestReservationAdjuster(factors={"west": 1.09, "retail": 1.07, "online": 1.32}), CapBatchedAccessRequestReservationAdjuster(cap=19264.0), BatchedAccessRequestReservationRevisionOffsetAdjuster(weight=1.57), MinimumBatchedAccessRequestReservationAdjuster(minimum=47.1)],
        trace=[],
        floor=0.6,
        ceiling=52093.5,
    )


@dataclass
class BatchedAccessRequestReservationView:
    """How screens and exports show a batched access request reservation."""

    code_text: str
    name: str
    country_text: str
    description_text: str
    revision_text: str
    job_id: str
    status_label: str


def to_batched_access_request_reservation_view(
    item: BatchedAccessRequestReservation,
) -> BatchedAccessRequestReservationView:
    return BatchedAccessRequestReservationView(
        code_text=item.code,
        name=item.name,
        country_text=item.country,
        description_text=truncate(item.description, 120),
        revision_text=str(item.revision),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_batched_access_request_reservation_views(
    items: list[BatchedAccessRequestReservation],
) -> list[BatchedAccessRequestReservationView]:
    views: list[BatchedAccessRequestReservationView] = []
    for item in items:
        views.append(to_batched_access_request_reservation_view(item))
    return views


def sum_batched_access_request_reservation_view(view: BatchedAccessRequestReservationView) -> float:
    parsed_revision = int(view.revision_text)
    return float(parsed_revision)


def batched_access_request_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def batched_access_request_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89634.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89634.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_masking_rule_policies_for_reservation(
    items: list[StrictMaskingRulePolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_batched_access_request_reservations_from_policy(
    items: list[StrictMaskingRulePolicy],
) -> list[BatchedAccessRequestReservation]:
    out: list[BatchedAccessRequestReservation] = []
    for item in items:
        derived = new_batched_access_request_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_batched_access_request_reservation(item: BatchedAccessRequestReservation) -> str:
    return regional_masking_rule_assignment_bucket(item.measured_value())
