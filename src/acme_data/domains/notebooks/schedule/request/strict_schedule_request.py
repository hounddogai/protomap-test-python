"""Strict schedule requests: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.milestone.pending_snapshot_proposal import PendingSnapshotProposal
from acme_data.domains.notebooks.snapshot.milestone.weighted_snapshot_milestone import (
    weighted_snapshot_milestone_bucket,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictScheduleRequestStatus(StrEnum):
    """Where a strict schedule request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictScheduleRequest:
    """A strict schedule request. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    discount: float
    contact_email: str
    row_count: int
    updated_at: int
    rate: float
    freshness_hours: int
    phone: str
    unit: str
    status: StrictScheduleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictScheduleRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictScheduleRequestStatus) -> bool:
        match self.status:
            case StrictScheduleRequestStatus.DRAFT:
                return next_ == StrictScheduleRequestStatus.CLOSED
            case StrictScheduleRequestStatus.PENDING:
                match next_:
                    case StrictScheduleRequestStatus.ACTIVE:
                        return True
                return False
            case StrictScheduleRequestStatus.ACTIVE:
                return next_ == StrictScheduleRequestStatus.SUSPENDED or next_ == StrictScheduleRequestStatus.CLOSED
            case StrictScheduleRequestStatus.SUSPENDED:
                match next_:
                    case StrictScheduleRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictScheduleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict schedule request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'strict schedule request'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) + self.rate, 2)

    def copy(self) -> StrictScheduleRequest:
        return StrictScheduleRequest(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            discount=self.discount,
            contact_email=self.contact_email,
            row_count=self.row_count,
            updated_at=self.updated_at,
            rate=self.rate,
            freshness_hours=self.freshness_hours,
            phone=self.phone,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_schedule_request(code: str, title: str) -> StrictScheduleRequest:
    """Starts a strict schedule request in status draft."""
    return StrictScheduleRequest(
        code=code,
        title=title,
        accuracy=0.0,
        discount=0.0,
        contact_email="",
        row_count=0,
        updated_at=0,
        rate=0.0,
        freshness_hours=0,
        phone="",
        unit="",
        status=StrictScheduleRequestStatus.DRAFT,
    )


class StrictScheduleRequestRule(Protocol):
    """A rule a strict schedule request must pass. Check returns its problems, or none."""

    def check(self, item: StrictScheduleRequest) -> list[str]: ...


@dataclass
class StrictScheduleRequestRequiredContactEmailRule:
    message: str

    def check(self, item: StrictScheduleRequest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictScheduleRequestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StrictScheduleRequest) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class StrictScheduleRequestAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: StrictScheduleRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is below minimum"]
        return []


@dataclass
class StrictScheduleRequestPhoneLengthRule:
    max_length: int

    def check(self, item: StrictScheduleRequest) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictScheduleRequestTitleLengthRule:
    max_length: int

    def check(self, item: StrictScheduleRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictScheduleRequestValidator:
    """Runs every rule of a strict schedule request."""

    rules: list[StrictScheduleRequestRule]

    def validate(self, item: StrictScheduleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictScheduleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictScheduleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_schedule_request_validator() -> StrictScheduleRequestValidator:
    return StrictScheduleRequestValidator(
        rules=[StrictScheduleRequestRequiredContactEmailRule(message="strict schedule request needs a value"), StrictScheduleRequestDiscountRangeRule(min=5.2, max=2935.3), StrictScheduleRequestAllowedContactEmailRule(allowed=["global", "primary"]), StrictScheduleRequestPhoneLengthRule(max_length=86400), StrictScheduleRequestTitleLengthRule(max_length=1000)],
    )


class StrictScheduleRequestStep(Protocol):
    """One step of the strict schedule request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictScheduleRequest, value: float) -> float: ...


@dataclass
class MinimumStrictScheduleRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictScheduleRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictScheduleRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictScheduleRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictScheduleRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictScheduleRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStrictScheduleRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictScheduleRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictScheduleRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictScheduleRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictScheduleRequestEngine:
    """Runs the strict schedule request steps in order and keeps a trace of each."""

    steps: list[StrictScheduleRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictScheduleRequest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[StrictScheduleRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_schedule_request_engine(flags: Registry) -> StrictScheduleRequestEngine:
    return StrictScheduleRequestEngine(
        steps=[MinimumStrictScheduleRequestAdjuster(minimum=21.3), RoundingStrictScheduleRequestAdjuster(step=0.25), TieredStrictScheduleRequestAdjuster(bounds=[3711.0, 4823.0], rates=[0.88, 0.95]), PercentStrictScheduleRequestAdjuster(percent=-10.5), FlaggedStrictScheduleRequestAdjuster(flags=flags, flag="strict-schedule-request-rolling", percent=7.6)],
        trace=[],
        floor=0.8,
        ceiling=2846.2,
    )


@dataclass
class StrictScheduleRequestView:
    """How screens and exports show a strict schedule request."""

    code: str
    title: str
    accuracy: str
    discount: str
    contact_email_text: str
    row_count: str
    updated_at: str
    rate_text: str
    freshness_hours: str
    phone: str
    unit: str
    status_label: str


def to_strict_schedule_request_view(item: StrictScheduleRequest) -> StrictScheduleRequestView:
    return StrictScheduleRequestView(
        code=truncate(item.code, 80),
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        discount=format(item.discount, ".2f"),
        contact_email_text=truncate(item.contact_email, 80),
        row_count=str(item.row_count),
        updated_at=str(item.updated_at),
        rate_text=format(item.rate, ".2f"),
        freshness_hours=str(item.freshness_hours),
        phone=item.phone,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_strict_schedule_request_views(items: list[StrictScheduleRequest]) -> list[StrictScheduleRequestView]:
    views: list[StrictScheduleRequestView] = []
    for item in items:
        views.append(to_strict_schedule_request_view(item))
    return views


def sum_strict_schedule_request_view(view: StrictScheduleRequestView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_discount = float(view.discount)
    parsed_row_count = int(view.row_count)
    return parsed_accuracy + parsed_discount + float(parsed_row_count)


def normalize_strict_schedule_request_code(code: str) -> str:
    """Puts a strict schedule request code in its canonical SSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSR-"):
        return clean
    return f"SSR-{clean.replace(' ', '-')}"


def probe_strict_schedule_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-schedule-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_schedule_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69104.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69104.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_snapshot_proposals_for_request(items: list[PendingSnapshotProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_strict_schedule_requests_from_proposal(
    items: list[PendingSnapshotProposal],
) -> list[StrictScheduleRequest]:
    out: list[StrictScheduleRequest] = []
    for item in items:
        derived = new_strict_schedule_request(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_strict_schedule_request(item: StrictScheduleRequest) -> str:
    return weighted_snapshot_milestone_bucket(item.effective_volume())
