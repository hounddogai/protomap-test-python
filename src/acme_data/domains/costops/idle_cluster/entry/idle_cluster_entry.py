"""Idle cluster entries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterEntryStatus(StrEnum):
    """Where a idle cluster entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IdleClusterEntry:
    """A idle cluster entry as the idle cluster team keeps it."""

    code: str
    name: str
    summary: str
    quantity: int
    freshness_hours: int
    watermark: int
    capacity: int
    owner_team: str
    status: IdleClusterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterEntryStatus) -> bool:
        match self.status:
            case IdleClusterEntryStatus.REQUESTED:
                return next_ == IdleClusterEntryStatus.EXPIRED
            case IdleClusterEntryStatus.GRANTED:
                return next_ == IdleClusterEntryStatus.REVOKED or next_ == IdleClusterEntryStatus.EXPIRED
            case IdleClusterEntryStatus.REVOKED:
                match next_:
                    case IdleClusterEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.watermark) - float(self.capacity), 2)

    def copy(self) -> IdleClusterEntry:
        return IdleClusterEntry(
            code=self.code,
            name=self.name,
            summary=self.summary,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            capacity=self.capacity,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_idle_cluster_entry(code: str, name: str) -> IdleClusterEntry:
    """Starts a idle cluster entry in status requested."""
    return IdleClusterEntry(
        code=code,
        name=name,
        summary="",
        quantity=0,
        freshness_hours=0,
        watermark=0,
        capacity=0,
        owner_team="",
        status=IdleClusterEntryStatus.REQUESTED,
    )


class IdleClusterEntryRule(Protocol):
    """A rule a idle cluster entry must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterEntry) -> list[str]: ...


@dataclass
class IdleClusterEntryRequiredSummaryRule:
    message: str

    def check(self, item: IdleClusterEntry) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterEntryCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterEntryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterEntry) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterEntryRequiredNameRule:
    message: str

    def check(self, item: IdleClusterEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterEntrySummaryLengthRule:
    max_length: int

    def check(self, item: IdleClusterEntry) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterEntryValidator:
    """Runs every rule of a idle cluster entry."""

    rules: list[IdleClusterEntryRule]

    def validate(self, item: IdleClusterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_entry_validator() -> IdleClusterEntryValidator:
    return IdleClusterEntryValidator(
        rules=[IdleClusterEntryRequiredSummaryRule(message="idle cluster entry needs an entry"), IdleClusterEntryCodeLengthRule(max_length=16), IdleClusterEntryCapacityRangeRule(min=255, max=3600), IdleClusterEntryRequiredNameRule(message="idle cluster entry needs an entry"), IdleClusterEntrySummaryLengthRule(max_length=255)],
    )


class IdleClusterEntryModifier(Protocol):
    """One step of the idle cluster entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterEntry, value: float) -> float: ...


@dataclass
class PercentIdleClusterEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIdleClusterEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIdleClusterEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapIdleClusterEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamIdleClusterEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: IdleClusterEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IdleClusterEntryEngine:
    """Runs the idle cluster entry steps in order and keeps a trace of each."""

    steps: list[IdleClusterEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IdleClusterEntry) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_idle_cluster_entry_engine() -> IdleClusterEntryEngine:
    return IdleClusterEntryEngine(
        steps=[PercentIdleClusterEntryAdjuster(percent=-7.2), RoundingIdleClusterEntryAdjuster(step=0.1), TieredIdleClusterEntryAdjuster(bounds=[1842.0, 8567.0, 9988.0], rates=[1.15, 1.11, 0.95]), CapIdleClusterEntryAdjuster(cap=47645.0), OwnerTeamIdleClusterEntryAdjuster(factors={"south": 0.71, "online": 0.87, "central": 1.32})],
        trace=[],
        floor=0.2,
        ceiling=87442.7,
    )


@dataclass
class IdleClusterEntryView:
    """How screens and exports show a idle cluster entry."""

    code: str
    name: str
    summary_text: str
    quantity: str
    freshness_hours_text: str
    watermark: str
    capacity: str
    owner_team_text: str
    status_label: str


def to_idle_cluster_entry_view(item: IdleClusterEntry) -> IdleClusterEntryView:
    return IdleClusterEntryView(
        code=item.code,
        name=truncate(item.name, 80),
        summary_text=truncate(item.summary, 80),
        quantity=str(item.quantity),
        freshness_hours_text=str(item.freshness_hours),
        watermark=str(item.watermark),
        capacity=str(item.capacity),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_entry_views(items: list[IdleClusterEntry]) -> list[IdleClusterEntryView]:
    views: list[IdleClusterEntryView] = []
    for item in items:
        views.append(to_idle_cluster_entry_view(item))
    return views


def sum_idle_cluster_entry_view(view: IdleClusterEntryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_quantity) + float(parsed_freshness_hours) + float(parsed_watermark)


def classify_idle_cluster_entry(score: float) -> str:
    """Names the band a idle cluster entry score falls in."""
    if score < 35.4:
        return "low"
    if score < 40.0:
        return "minimal"
    if score < 52.7:
        return "high"
    return "watch"


def idle_cluster_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def idle_cluster_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
