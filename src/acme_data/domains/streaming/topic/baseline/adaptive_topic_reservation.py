"""Adaptive topic reservations: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.policy.consumer_lag_policy import consumer_lag_policy_bucket
from acme_data.domains.streaming.consumer_lag.policy.legacy_consumer_lag_ledger import LegacyConsumerLagLedger
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveTopicReservationStatus(StrEnum):
    """Where a adaptive topic reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveTopicReservation:
    """A adaptive topic reservation as the topic team keeps it."""

    code: str
    label: str
    approved: bool
    sample_rate: float
    freshness_hours: int
    owner_id: str
    cost: float
    source: str
    retries: int
    status: AdaptiveTopicReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTopicReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTopicReservationStatus) -> bool:
        match self.status:
            case AdaptiveTopicReservationStatus.OPEN:
                return next_ == AdaptiveTopicReservationStatus.REOPENED
            case AdaptiveTopicReservationStatus.IN_REVIEW:
                return next_ == AdaptiveTopicReservationStatus.ARCHIVED
            case AdaptiveTopicReservationStatus.RESOLVED:
                return next_ == AdaptiveTopicReservationStatus.ARCHIVED
            case AdaptiveTopicReservationStatus.REOPENED:
                match next_:
                    case AdaptiveTopicReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveTopicReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive topic reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(self.cost - self.sample_rate, 2)

    def copy(self) -> AdaptiveTopicReservation:
        return AdaptiveTopicReservation(
            code=self.code,
            label=self.label,
            approved=self.approved,
            sample_rate=self.sample_rate,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            cost=self.cost,
            source=self.source,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_topic_reservation(code: str, label: str) -> AdaptiveTopicReservation:
    """Starts a adaptive topic reservation in status open."""
    return AdaptiveTopicReservation(
        code=code,
        label=label,
        approved=False,
        sample_rate=0.0,
        freshness_hours=0,
        owner_id="",
        cost=0.0,
        source="",
        retries=0,
        status=AdaptiveTopicReservationStatus.OPEN,
    )


class AdaptiveTopicReservationRule(Protocol):
    """A rule a adaptive topic reservation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveTopicReservation) -> list[str]: ...


@dataclass
class AdaptiveTopicReservationLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveTopicReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveTopicReservationRequiredOwnerIdRule:
    message: str

    def check(self, item: AdaptiveTopicReservation) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTopicReservationOwnerIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveTopicReservation) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveTopicReservationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveTopicReservation) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveTopicReservationValidator:
    """Runs every rule of a adaptive topic reservation."""

    rules: list[AdaptiveTopicReservationRule]

    def validate(self, item: AdaptiveTopicReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveTopicReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveTopicReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_topic_reservation_validator() -> AdaptiveTopicReservationValidator:
    return AdaptiveTopicReservationValidator(
        rules=[AdaptiveTopicReservationLabelLengthRule(max_length=16), AdaptiveTopicReservationRequiredOwnerIdRule(message="adaptive topic reservation needs this field"), AdaptiveTopicReservationOwnerIdLengthRule(max_length=255), AdaptiveTopicReservationSampleRateRangeRule(min=9.1, max=4127.1)],
    )


class AdaptiveTopicReservationFactor(Protocol):
    """One step of the adaptive topic reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveTopicReservation, value: float) -> float: ...


@dataclass
class TieredAdaptiveTopicReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveTopicReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveTopicReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveTopicReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAdaptiveTopicReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveTopicReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveTopicReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveTopicReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveTopicReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveTopicReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveTopicReservationEngine:
    """Runs the adaptive topic reservation steps in order and keeps a trace of each."""

    steps: list[AdaptiveTopicReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveTopicReservation) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveTopicReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_topic_reservation_engine(flags: Registry) -> AdaptiveTopicReservationEngine:
    return AdaptiveTopicReservationEngine(
        steps=[TieredAdaptiveTopicReservationAdjuster(bounds=[746.0, 3472.0, 5137.0, 7896.0], rates=[1.09, 1.13, 1.16, 0.81]), PercentAdaptiveTopicReservationAdjuster(percent=17.3), FlaggedAdaptiveTopicReservationAdjuster(flags=flags, flag="adaptive-topic-reservation-legacy", percent=-2.5), CapAdaptiveTopicReservationAdjuster(cap=11864.0), RoundingAdaptiveTopicReservationAdjuster(step=0.1)],
        trace=[],
        floor=4.7,
        ceiling=65483.6,
    )


@dataclass
class AdaptiveTopicReservationView:
    """How screens and exports show a adaptive topic reservation."""

    code: str
    label: str
    approved_text: str
    sample_rate: str
    freshness_hours: str
    owner_id: str
    cost_text: str
    source: str
    retries_text: str
    status_label: str


def to_adaptive_topic_reservation_view(item: AdaptiveTopicReservation) -> AdaptiveTopicReservationView:
    return AdaptiveTopicReservationView(
        code=item.code,
        label=item.label,
        approved_text=f"{item.approved}",
        sample_rate=format(item.sample_rate, ".2f"),
        freshness_hours=str(item.freshness_hours),
        owner_id=item.owner_id,
        cost_text=format(item.cost, ".2f"),
        source=truncate(item.source, 120),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_topic_reservation_views(
    items: list[AdaptiveTopicReservation],
) -> list[AdaptiveTopicReservationView]:
    views: list[AdaptiveTopicReservationView] = []
    for item in items:
        views.append(to_adaptive_topic_reservation_view(item))
    return views


def sum_adaptive_topic_reservation_view(view: AdaptiveTopicReservationView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_cost = float(view.cost_text)
    return parsed_sample_rate + float(parsed_freshness_hours) + parsed_cost


def adaptive_topic_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def adaptive_topic_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32645.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32645.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_topic_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_adaptive_topic_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-topic-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_consumer_lag_ledgers_for_reservation(items: list[LegacyConsumerLagLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_adaptive_topic_reservations_from_ledger(
    items: list[LegacyConsumerLagLedger],
) -> list[AdaptiveTopicReservation]:
    out: list[AdaptiveTopicReservation] = []
    for item in items:
        derived = new_adaptive_topic_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_adaptive_topic_reservation(item: AdaptiveTopicReservation) -> str:
    return consumer_lag_policy_bucket(item.projected_load())
