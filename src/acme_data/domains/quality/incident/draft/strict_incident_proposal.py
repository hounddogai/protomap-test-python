"""Strict incident proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StrictIncidentProposalStatus(StrEnum):
    """Where a strict incident proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictIncidentProposal:
    """The record of a strict incident proposal and its current status."""

    code: str
    label: str
    partition: str
    owner_id: str
    weight: float
    category: str
    pinned: bool
    freshness_hours: int
    description: str
    attempts: int
    status: StrictIncidentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIncidentProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictIncidentProposalStatus) -> bool:
        match self.status:
            case StrictIncidentProposalStatus.IDLE:
                match next_:
                    case StrictIncidentProposalStatus.WARMING | StrictIncidentProposalStatus.READY:
                        return True
                return False
            case StrictIncidentProposalStatus.WARMING:
                match next_:
                    case StrictIncidentProposalStatus.READY | StrictIncidentProposalStatus.STOPPED:
                        return True
                return False
            case StrictIncidentProposalStatus.READY:
                return next_ == StrictIncidentProposalStatus.DRAINING or next_ == StrictIncidentProposalStatus.STOPPED
            case StrictIncidentProposalStatus.DRAINING:
                return next_ == StrictIncidentProposalStatus.STOPPED
        return False

    def move_to(self, next_: StrictIncidentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict incident proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.weight + float(self.freshness_hours), 2)

    def copy(self) -> StrictIncidentProposal:
        return StrictIncidentProposal(
            code=self.code,
            label=self.label,
            partition=self.partition,
            owner_id=self.owner_id,
            weight=self.weight,
            category=self.category,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            description=self.description,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_incident_proposal(code: str, label: str) -> StrictIncidentProposal:
    """Starts a strict incident proposal in status idle."""
    return StrictIncidentProposal(
        code=code,
        label=label,
        partition="",
        owner_id="",
        weight=0.0,
        category="",
        pinned=False,
        freshness_hours=0,
        description="",
        attempts=0,
        status=StrictIncidentProposalStatus.IDLE,
    )


class StrictIncidentProposalRule(Protocol):
    """A rule a strict incident proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictIncidentProposal) -> list[str]: ...


@dataclass
class StrictIncidentProposalRequiredPartitionRule:
    message: str

    def check(self, item: StrictIncidentProposal) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentProposalPinnedGuardRule:
    limit: float

    def check(self, item: StrictIncidentProposal) -> list[str]:
        if item.pinned and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictIncidentProposalFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: StrictIncidentProposal) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictIncidentProposalCodeLengthRule:
    max_length: int

    def check(self, item: StrictIncidentProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictIncidentProposalRequiredLabelRule:
    message: str

    def check(self, item: StrictIncidentProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentProposalValidator:
    """Runs every rule of a strict incident proposal."""

    rules: list[StrictIncidentProposalRule]

    def validate(self, item: StrictIncidentProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictIncidentProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictIncidentProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_incident_proposal_validator() -> StrictIncidentProposalValidator:
    return StrictIncidentProposalValidator(
        rules=[StrictIncidentProposalRequiredPartitionRule(message="strict incident proposal needs an entry"), StrictIncidentProposalPinnedGuardRule(limit=8.9), StrictIncidentProposalFreshnessHoursRangeRule(min=16, max=120), StrictIncidentProposalCodeLengthRule(max_length=255), StrictIncidentProposalRequiredLabelRule(message="strict incident proposal needs this field")],
    )


class StrictIncidentProposalModifier(Protocol):
    """One step of the strict incident proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictIncidentProposal, value: float) -> float: ...


@dataclass
class RoundingStrictIncidentProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictIncidentProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryStrictIncidentProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StrictIncidentProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictIncidentProposalFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: StrictIncidentProposal, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentStrictIncidentProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictIncidentProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictIncidentProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictIncidentProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictIncidentProposalEngine:
    """Runs the strict incident proposal steps in order and keeps a trace of each."""

    steps: list[StrictIncidentProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictIncidentProposal) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[StrictIncidentProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_incident_proposal_engine() -> StrictIncidentProposalEngine:
    return StrictIncidentProposalEngine(
        steps=[RoundingStrictIncidentProposalAdjuster(step=0.25), CategoryStrictIncidentProposalAdjuster(factors={"north": 1.24, "online": 0.87}), StrictIncidentProposalFreshnessHoursOffsetAdjuster(weight=1.13), PercentStrictIncidentProposalAdjuster(percent=10.1), TieredStrictIncidentProposalAdjuster(bounds=[2317.0, 5042.0, 8366.0, 8940.0], rates=[0.91, 0.89, 1.0, 0.83])],
        trace=[],
        floor=1.3,
        ceiling=41677.5,
    )


@dataclass
class StrictIncidentProposalView:
    """How screens and exports show a strict incident proposal."""

    code: str
    label: str
    partition_text: str
    owner_id: str
    weight: str
    category: str
    pinned: str
    freshness_hours: str
    description: str
    attempts: str
    status_label: str


def to_strict_incident_proposal_view(item: StrictIncidentProposal) -> StrictIncidentProposalView:
    return StrictIncidentProposalView(
        code=truncate(item.code, 40),
        label=item.label,
        partition_text=item.partition,
        owner_id=item.owner_id,
        weight=format(item.weight, ".2f"),
        category=item.category,
        pinned=f"{item.pinned}",
        freshness_hours=str(item.freshness_hours),
        description=item.description,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_strict_incident_proposal_views(items: list[StrictIncidentProposal]) -> list[StrictIncidentProposalView]:
    views: list[StrictIncidentProposalView] = []
    for item in items:
        views.append(to_strict_incident_proposal_view(item))
    return views


def sum_strict_incident_proposal_view(view: StrictIncidentProposalView) -> float:
    parsed_weight = float(view.weight)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_attempts = int(view.attempts)
    return parsed_weight + float(parsed_freshness_hours) + float(parsed_attempts)


def strict_incident_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_strict_incident_proposal_code(code: str) -> str:
    """Puts a strict incident proposal code in its canonical SIP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SIP-"):
        return clean
    return f"SIP-{clean.replace(' ', '-')}"
