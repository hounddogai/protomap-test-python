"""Weighted throttle slots: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedThrottleSlotStatus(StrEnum):
    """Where a weighted throttle slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedThrottleSlot:
    """A weighted throttle slot as the throttle team keeps it."""

    code: str
    title: str
    reviewer: str
    owner_team: str
    threshold: float
    description: str
    phone: str
    visible: bool
    ends_at: int
    maximum: float
    status: WeightedThrottleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedThrottleSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedThrottleSlotStatus) -> bool:
        match self.status:
            case WeightedThrottleSlotStatus.OPEN:
                return next_ == WeightedThrottleSlotStatus.RESOLVED or next_ == WeightedThrottleSlotStatus.REOPENED
            case WeightedThrottleSlotStatus.IN_REVIEW:
                match next_:
                    case WeightedThrottleSlotStatus.RESOLVED:
                        return True
                return False
            case WeightedThrottleSlotStatus.RESOLVED:
                return next_ == WeightedThrottleSlotStatus.ARCHIVED
            case WeightedThrottleSlotStatus.REOPENED:
                return next_ == WeightedThrottleSlotStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedThrottleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted throttle slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.ends_at) * self.maximum, 2)

    def copy(self) -> WeightedThrottleSlot:
        return WeightedThrottleSlot(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            threshold=self.threshold,
            description=self.description,
            phone=self.phone,
            visible=self.visible,
            ends_at=self.ends_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_throttle_slot(code: str, title: str) -> WeightedThrottleSlot:
    """Starts a weighted throttle slot in status open."""
    return WeightedThrottleSlot(
        code=code,
        title=title,
        reviewer="",
        owner_team="",
        threshold=0.0,
        description="",
        phone="",
        visible=False,
        ends_at=0,
        maximum=0.0,
        status=WeightedThrottleSlotStatus.OPEN,
    )


class WeightedThrottleSlotRule(Protocol):
    """A rule a weighted throttle slot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedThrottleSlot) -> list[str]: ...


@dataclass
class WeightedThrottleSlotCodeLengthRule:
    max_length: int

    def check(self, item: WeightedThrottleSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedThrottleSlotRequiredCodeRule:
    message: str

    def check(self, item: WeightedThrottleSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedThrottleSlotCodePrefixRule:
    prefix: str

    def check(self, item: WeightedThrottleSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedThrottleSlotRequiredOwnerTeamRule:
    message: str

    def check(self, item: WeightedThrottleSlot) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedThrottleSlotMaximumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedThrottleSlot) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedThrottleSlotOwnerTeamLengthRule:
    max_length: int

    def check(self, item: WeightedThrottleSlot) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedThrottleSlotValidator:
    """Runs every rule of a weighted throttle slot."""

    rules: list[WeightedThrottleSlotRule]

    def validate(self, item: WeightedThrottleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedThrottleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedThrottleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_throttle_slot_validator() -> WeightedThrottleSlotValidator:
    return WeightedThrottleSlotValidator(
        rules=[WeightedThrottleSlotCodeLengthRule(max_length=255), WeightedThrottleSlotRequiredCodeRule(message="weighted throttle slot needs an entry"), WeightedThrottleSlotCodePrefixRule(prefix="REF"), WeightedThrottleSlotRequiredOwnerTeamRule(message="weighted throttle slot needs an entry"), WeightedThrottleSlotMaximumRangeRule(min=0.6, max=4071.0), WeightedThrottleSlotOwnerTeamLengthRule(max_length=86400)],
    )


class WeightedThrottleSlotStep(Protocol):
    """One step of the weighted throttle slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedThrottleSlot, value: float) -> float: ...


@dataclass
class WeightedThrottleSlotThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: WeightedThrottleSlot, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentWeightedThrottleSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedThrottleSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedThrottleSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedThrottleSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedThrottleSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedThrottleSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedThrottleSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedThrottleSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamWeightedThrottleSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: WeightedThrottleSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedThrottleSlotEngine:
    """Runs the weighted throttle slot steps in order and keeps a trace of each."""

    steps: list[WeightedThrottleSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedThrottleSlot) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedThrottleSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_throttle_slot_engine(flags: Registry) -> WeightedThrottleSlotEngine:
    return WeightedThrottleSlotEngine(
        steps=[WeightedThrottleSlotThresholdOffsetAdjuster(weight=0.97), PercentWeightedThrottleSlotAdjuster(percent=-23.0), FlaggedWeightedThrottleSlotAdjuster(flags=flags, flag="weighted-throttle-slot-weighted", percent=3.9), MinimumWeightedThrottleSlotAdjuster(minimum=40.0), TieredWeightedThrottleSlotAdjuster(bounds=[5411.0, 7702.0], rates=[1.08, 0.93]), OwnerTeamWeightedThrottleSlotAdjuster(factors={"west": 1.24, "retail": 0.76, "east": 0.94})],
        trace=[],
        floor=1.2,
        ceiling=52297.7,
    )


@dataclass
class WeightedThrottleSlotView:
    """How screens and exports show a weighted throttle slot."""

    code: str
    title: str
    reviewer: str
    owner_team: str
    threshold: str
    description: str
    phone: str
    visible: str
    ends_at: str
    maximum: str
    status_label: str


def to_weighted_throttle_slot_view(item: WeightedThrottleSlot) -> WeightedThrottleSlotView:
    return WeightedThrottleSlotView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 64),
        reviewer=item.reviewer,
        owner_team=truncate(item.owner_team, 64),
        threshold=format(item.threshold, ".2f"),
        description=truncate(item.description, 64),
        phone=item.phone,
        visible=f"{item.visible}",
        ends_at=str(item.ends_at),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_throttle_slot_views(items: list[WeightedThrottleSlot]) -> list[WeightedThrottleSlotView]:
    views: list[WeightedThrottleSlotView] = []
    for item in items:
        views.append(to_weighted_throttle_slot_view(item))
    return views


def sum_weighted_throttle_slot_view(view: WeightedThrottleSlotView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_ends_at = int(view.ends_at)
    parsed_maximum = float(view.maximum)
    return parsed_threshold + float(parsed_ends_at) + parsed_maximum


def normalize_weighted_throttle_slot_code(code: str) -> str:
    """Puts a weighted throttle slot code in its canonical WTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WTS-"):
        return clean
    return f"WTS-{clean.replace(' ', '-')}"


def weighted_throttle_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_weighted_throttle_slot(score: float) -> str:
    """Names the band a weighted throttle slot score falls in."""
    if score < 13.8:
        return "elevated"
    if score < 34.8:
        return "medium"
    if score < 76.7:
        return "critical"
    if score < 83.2:
        return "high"
    return "minimal"


def probe_weighted_throttle_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-throttle-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
