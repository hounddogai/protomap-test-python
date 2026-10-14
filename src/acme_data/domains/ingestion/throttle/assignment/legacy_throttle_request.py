"""Legacy throttle requests: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LegacyThrottleRequestStatus(StrEnum):
    """Where a legacy throttle request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyThrottleRequest:
    """A legacy throttle request as the throttle team keeps it."""

    code: str
    label: str
    tags: list[str]
    starts_at: int
    segment: str
    currency: str
    ratio: float
    cost: float
    status: LegacyThrottleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyThrottleRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyThrottleRequestStatus) -> bool:
        match self.status:
            case LegacyThrottleRequestStatus.IDLE:
                match next_:
                    case LegacyThrottleRequestStatus.DRAINING:
                        return True
                return False
            case LegacyThrottleRequestStatus.WARMING:
                return next_ == LegacyThrottleRequestStatus.READY or next_ == LegacyThrottleRequestStatus.DRAINING
            case LegacyThrottleRequestStatus.READY:
                return next_ == LegacyThrottleRequestStatus.DRAINING or next_ == LegacyThrottleRequestStatus.STOPPED
            case LegacyThrottleRequestStatus.DRAINING:
                match next_:
                    case LegacyThrottleRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyThrottleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy throttle request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.cost - float(self.starts_at), 2)

    def copy(self) -> LegacyThrottleRequest:
        return LegacyThrottleRequest(
            code=self.code,
            label=self.label,
            tags=self.tags,
            starts_at=self.starts_at,
            segment=self.segment,
            currency=self.currency,
            ratio=self.ratio,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_throttle_request(code: str, label: str) -> LegacyThrottleRequest:
    """Starts a legacy throttle request in status idle."""
    return LegacyThrottleRequest(
        code=code,
        label=label,
        tags=[],
        starts_at=0,
        segment="",
        currency="",
        ratio=0.0,
        cost=0.0,
        status=LegacyThrottleRequestStatus.IDLE,
    )


class LegacyThrottleRequestRule(Protocol):
    """A rule a legacy throttle request must pass. Check returns its problems, or none."""

    def check(self, item: LegacyThrottleRequest) -> list[str]: ...


@dataclass
class LegacyThrottleRequestCurrencyLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleRequest) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleRequestRequiredSegmentRule:
    message: str

    def check(self, item: LegacyThrottleRequest) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyThrottleRequestAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: LegacyThrottleRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is not allowed"]
        return []


@dataclass
class LegacyThrottleRequestCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyThrottleRequest) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LegacyThrottleRequestRequiredLabelRule:
    message: str

    def check(self, item: LegacyThrottleRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyThrottleRequestValidator:
    """Runs every rule of a legacy throttle request."""

    rules: list[LegacyThrottleRequestRule]

    def validate(self, item: LegacyThrottleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyThrottleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyThrottleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_throttle_request_validator() -> LegacyThrottleRequestValidator:
    return LegacyThrottleRequestValidator(
        rules=[LegacyThrottleRequestCurrencyLengthRule(max_length=3600), LegacyThrottleRequestRequiredSegmentRule(message="legacy throttle request needs a value"), LegacyThrottleRequestAllowedCurrencyRule(allowed=[]), LegacyThrottleRequestCostRangeRule(min=4.6, max=1057.2), LegacyThrottleRequestRequiredLabelRule(message="legacy throttle request needs an entry")],
    )


def legacy_throttle_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_throttle_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
