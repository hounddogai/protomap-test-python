"""Idle cluster proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterProposalStatus(StrEnum):
    """Where a idle cluster proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterProposal:
    """The record of a idle cluster proposal and its current status."""

    code: str
    label: str
    phone: str
    batch_size: int
    owner_id: str
    column: str
    schema_version: int
    channel: str
    capacity: int
    retries: int
    status: IdleClusterProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterProposalStatus) -> bool:
        match self.status:
            case IdleClusterProposalStatus.DRAFT:
                match next_:
                    case IdleClusterProposalStatus.PENDING | IdleClusterProposalStatus.ACTIVE:
                        return True
                return False
            case IdleClusterProposalStatus.PENDING:
                match next_:
                    case IdleClusterProposalStatus.CLOSED:
                        return True
                return False
            case IdleClusterProposalStatus.ACTIVE:
                match next_:
                    case IdleClusterProposalStatus.CLOSED:
                        return True
                return False
            case IdleClusterProposalStatus.SUSPENDED:
                return next_ == IdleClusterProposalStatus.CLOSED
        return False

    def move_to(self, next_: IdleClusterProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(float(self.capacity) * float(self.schema_version), 2)

    def copy(self) -> IdleClusterProposal:
        return IdleClusterProposal(
            code=self.code,
            label=self.label,
            phone=self.phone,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            column=self.column,
            schema_version=self.schema_version,
            channel=self.channel,
            capacity=self.capacity,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_idle_cluster_proposal(code: str, label: str) -> IdleClusterProposal:
    """Starts a idle cluster proposal in status draft."""
    return IdleClusterProposal(
        code=code,
        label=label,
        phone="",
        batch_size=0,
        owner_id="",
        column="",
        schema_version=0,
        channel="",
        capacity=0,
        retries=0,
        status=IdleClusterProposalStatus.DRAFT,
    )


class IdleClusterProposalRule(Protocol):
    """A rule a idle cluster proposal must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterProposal) -> list[str]: ...


@dataclass
class IdleClusterProposalPhoneLengthRule:
    max_length: int

    def check(self, item: IdleClusterProposal) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterProposalBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterProposal) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterProposal) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterProposalRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterProposalRequiredLabelRule:
    message: str

    def check(self, item: IdleClusterProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterProposalValidator:
    """Runs every rule of a idle cluster proposal."""

    rules: list[IdleClusterProposalRule]

    def validate(self, item: IdleClusterProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_proposal_validator() -> IdleClusterProposalValidator:
    return IdleClusterProposalValidator(
        rules=[IdleClusterProposalPhoneLengthRule(max_length=16), IdleClusterProposalBatchSizeRangeRule(min=32, max=86400), IdleClusterProposalRetriesRangeRule(min=80, max=3600), IdleClusterProposalRequiredCodeRule(message="idle cluster proposal needs an entry"), IdleClusterProposalRequiredLabelRule(message="idle cluster proposal needs this field")],
    )


class IdleClusterProposalModifier(Protocol):
    """One step of the idle cluster proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterProposal, value: float) -> float: ...


@dataclass
class MinimumIdleClusterProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedIdleClusterProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIdleClusterProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIdleClusterProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelIdleClusterProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: IdleClusterProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IdleClusterProposalEngine:
    """Runs the idle cluster proposal steps in order and keeps a trace of each."""

    steps: list[IdleClusterProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterProposal) -> float:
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

    def evaluate_all(self, items: list[IdleClusterProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_proposal_engine(flags: Registry) -> IdleClusterProposalEngine:
    return IdleClusterProposalEngine(
        steps=[MinimumIdleClusterProposalAdjuster(minimum=15.6), FlaggedIdleClusterProposalAdjuster(flags=flags, flag="idle-cluster-proposal-primary", percent=9.0), CapIdleClusterProposalAdjuster(cap=41226.0), TieredIdleClusterProposalAdjuster(bounds=[2307.0, 5647.0, 6183.0], rates=[1.02, 1.16, 0.97]), ChannelIdleClusterProposalAdjuster(factors={"south": 1.31, "east": 1.28, "north": 0.99})],
        trace=[],
        floor=0.7,
        ceiling=28727.9,
    )


@dataclass
class IdleClusterProposalView:
    """How screens and exports show a idle cluster proposal."""

    code_text: str
    label_text: str
    phone: str
    batch_size_text: str
    owner_id: str
    column: str
    schema_version: str
    channel_text: str
    capacity: str
    retries: str
    status_label: str


def to_idle_cluster_proposal_view(item: IdleClusterProposal) -> IdleClusterProposalView:
    return IdleClusterProposalView(
        code_text=truncate(item.code, 80),
        label_text=truncate(item.label, 80),
        phone=item.phone,
        batch_size_text=str(item.batch_size),
        owner_id=item.owner_id,
        column=item.column,
        schema_version=str(item.schema_version),
        channel_text=item.channel,
        capacity=str(item.capacity),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_proposal_views(items: list[IdleClusterProposal]) -> list[IdleClusterProposalView]:
    views: list[IdleClusterProposalView] = []
    for item in items:
        views.append(to_idle_cluster_proposal_view(item))
    return views


def sum_idle_cluster_proposal_view(view: IdleClusterProposalView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_schema_version = int(view.schema_version)
    parsed_capacity = int(view.capacity)
    return float(parsed_batch_size) + float(parsed_schema_version) + float(parsed_capacity)


def idle_cluster_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_idle_cluster_proposal(score: float) -> str:
    """Names the band a idle cluster proposal score falls in."""
    if score < 34.9:
        return "watch"
    if score < 66.4:
        return "minimal"
    return "critical"


def merge_idle_cluster_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
