"""Consumer lag allocations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ConsumerLagAllocationStatus(StrEnum):
    """Where a consumer lag allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsumerLagAllocation:
    """One consumer lag allocation, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    contact_email: str
    title: str
    owner_id: str
    created_at: int
    tags: list[str]
    job_id: str
    status: ConsumerLagAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagAllocationStatus) -> bool:
        match self.status:
            case ConsumerLagAllocationStatus.IDLE:
                return next_ == ConsumerLagAllocationStatus.READY or next_ == ConsumerLagAllocationStatus.DRAINING
            case ConsumerLagAllocationStatus.WARMING:
                return next_ == ConsumerLagAllocationStatus.READY or next_ == ConsumerLagAllocationStatus.STOPPED
            case ConsumerLagAllocationStatus.READY:
                match next_:
                    case ConsumerLagAllocationStatus.STOPPED:
                        return True
                return False
            case ConsumerLagAllocationStatus.DRAINING:
                return next_ == ConsumerLagAllocationStatus.STOPPED
        return False

    def move_to(self, next_: ConsumerLagAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.created_at) + float(self.version), 2)

    def copy(self) -> ConsumerLagAllocation:
        return ConsumerLagAllocation(
            code=self.code,
            label=self.label,
            version=self.version,
            contact_email=self.contact_email,
            title=self.title,
            owner_id=self.owner_id,
            created_at=self.created_at,
            tags=self.tags,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_allocation(code: str, label: str) -> ConsumerLagAllocation:
    """Starts a consumer lag allocation in status idle."""
    return ConsumerLagAllocation(
        code=code,
        label=label,
        version=0,
        contact_email="",
        title="",
        owner_id="",
        created_at=0,
        tags=[],
        job_id="",
        status=ConsumerLagAllocationStatus.IDLE,
    )


class ConsumerLagAllocationRule(Protocol):
    """A rule a consumer lag allocation must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagAllocation) -> list[str]: ...


@dataclass
class ConsumerLagAllocationContactEmailLengthRule:
    max_length: int

    def check(self, item: ConsumerLagAllocation) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagAllocationRequiredContactEmailRule:
    message: str

    def check(self, item: ConsumerLagAllocation) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ConsumerLagAllocationRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAllocationLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagAllocationValidator:
    """Runs every rule of a consumer lag allocation."""

    rules: list[ConsumerLagAllocationRule]

    def validate(self, item: ConsumerLagAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_allocation_validator() -> ConsumerLagAllocationValidator:
    return ConsumerLagAllocationValidator(
        rules=[ConsumerLagAllocationContactEmailLengthRule(max_length=120), ConsumerLagAllocationRequiredContactEmailRule(message="consumer lag allocation needs a value"), ConsumerLagAllocationAllowedCodeRule(allowed=["global", "tiered"]), ConsumerLagAllocationRequiredCodeRule(message="consumer lag allocation needs this field"), ConsumerLagAllocationLabelLengthRule(max_length=255)],
    )


class ConsumerLagAllocationAdjuster(Protocol):
    """One step of the consumer lag allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagAllocation, value: float) -> float: ...


@dataclass
class TieredConsumerLagAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapConsumerLagAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConsumerLagAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagAllocationVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ConsumerLagAllocation, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumConsumerLagAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsumerLagAllocationEngine:
    """Runs the consumer lag allocation steps in order and keeps a trace of each."""

    steps: list[ConsumerLagAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagAllocation) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_allocation_engine() -> ConsumerLagAllocationEngine:
    return ConsumerLagAllocationEngine(
        steps=[TieredConsumerLagAllocationAdjuster(bounds=[4550.0, 5292.0, 9268.0], rates=[1.14, 0.83, 0.87]), CapConsumerLagAllocationAdjuster(cap=13557.0), PercentConsumerLagAllocationAdjuster(percent=-23.8), ConsumerLagAllocationVersionOffsetAdjuster(weight=0.28), MinimumConsumerLagAllocationAdjuster(minimum=41.9)],
        trace=[],
        floor=1.5,
        ceiling=47718.1,
    )


@dataclass
class ConsumerLagAllocationView:
    """How screens and exports show a consumer lag allocation."""

    code: str
    label_text: str
    version: str
    contact_email: str
    title_text: str
    owner_id: str
    created_at: str
    job_id: str
    status_label: str


def to_consumer_lag_allocation_view(item: ConsumerLagAllocation) -> ConsumerLagAllocationView:
    return ConsumerLagAllocationView(
        code=item.code,
        label_text=truncate(item.label, 80),
        version=str(item.version),
        contact_email=truncate(item.contact_email, 80),
        title_text=item.title,
        owner_id=item.owner_id,
        created_at=str(item.created_at),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_allocation_views(items: list[ConsumerLagAllocation]) -> list[ConsumerLagAllocationView]:
    views: list[ConsumerLagAllocationView] = []
    for item in items:
        views.append(to_consumer_lag_allocation_view(item))
    return views


def sum_consumer_lag_allocation_view(view: ConsumerLagAllocationView) -> float:
    parsed_version = int(view.version)
    parsed_created_at = int(view.created_at)
    return float(parsed_version) + float(parsed_created_at)


def consumer_lag_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_consumer_lag_allocation(score: float) -> str:
    """Names the band a consumer lag allocation score falls in."""
    if score < 13.8:
        return "low"
    if score < 21.2:
        return "critical"
    return "minimal"
