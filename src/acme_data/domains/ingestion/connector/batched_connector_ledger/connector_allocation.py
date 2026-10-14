"""Connector allocations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConnectorAllocationStatus(StrEnum):
    """Where a connector allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorAllocation:
    """The record of a connector allocation and its current status."""

    code: str
    name: str
    phone: str
    threshold: float
    row_count: int
    segment: str
    channel: str
    retries: int
    status: ConnectorAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorAllocationStatus) -> bool:
        match self.status:
            case ConnectorAllocationStatus.DRAFT:
                match next_:
                    case ConnectorAllocationStatus.SUSPENDED:
                        return True
                return False
            case ConnectorAllocationStatus.PENDING:
                match next_:
                    case ConnectorAllocationStatus.SUSPENDED | ConnectorAllocationStatus.CLOSED:
                        return True
                return False
            case ConnectorAllocationStatus.ACTIVE:
                match next_:
                    case ConnectorAllocationStatus.SUSPENDED:
                        return True
                return False
            case ConnectorAllocationStatus.SUSPENDED:
                match next_:
                    case ConnectorAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.row_count) - float(self.retries), 2)

    def copy(self) -> ConnectorAllocation:
        return ConnectorAllocation(
            code=self.code,
            name=self.name,
            phone=self.phone,
            threshold=self.threshold,
            row_count=self.row_count,
            segment=self.segment,
            channel=self.channel,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_connector_allocation(code: str, name: str) -> ConnectorAllocation:
    """Starts a connector allocation in status draft."""
    return ConnectorAllocation(
        code=code,
        name=name,
        phone="",
        threshold=0.0,
        row_count=0,
        segment="",
        channel="",
        retries=0,
        status=ConnectorAllocationStatus.DRAFT,
    )


class ConnectorAllocationRule(Protocol):
    """A rule a connector allocation must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorAllocation) -> list[str]: ...


@dataclass
class ConnectorAllocationRequiredPhoneRule:
    message: str

    def check(self, item: ConnectorAllocation) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAllocationCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorAllocationRequiredSegmentRule:
    message: str

    def check(self, item: ConnectorAllocation) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAllocationValidator:
    """Runs every rule of a connector allocation."""

    rules: list[ConnectorAllocationRule]

    def validate(self, item: ConnectorAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_allocation_validator() -> ConnectorAllocationValidator:
    return ConnectorAllocationValidator(
        rules=[ConnectorAllocationRequiredPhoneRule(message="connector allocation needs a value"), ConnectorAllocationCodePrefixRule(prefix="OPS"), ConnectorAllocationRequiredSegmentRule(message="connector allocation needs an entry")],
    )


class ConnectorAllocationAdjuster(Protocol):
    """One step of the connector allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorAllocation, value: float) -> float: ...


@dataclass
class CapConnectorAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConnectorAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorAllocationRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ConnectorAllocation, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumConnectorAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingConnectorAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredConnectorAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConnectorAllocationEngine:
    """Runs the connector allocation steps in order and keeps a trace of each."""

    steps: list[ConnectorAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorAllocation) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ConnectorAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_allocation_engine() -> ConnectorAllocationEngine:
    return ConnectorAllocationEngine(
        steps=[CapConnectorAllocationAdjuster(cap=44766.0), PercentConnectorAllocationAdjuster(percent=-17.3), ConnectorAllocationRetriesOffsetAdjuster(weight=0.5), MinimumConnectorAllocationAdjuster(minimum=48.2), RoundingConnectorAllocationAdjuster(step=0.5), TieredConnectorAllocationAdjuster(bounds=[5746.0, 6771.0, 8269.0, 8427.0], rates=[1.07, 0.88, 0.99, 0.97])],
        trace=[],
        floor=4.9,
        ceiling=10913.3,
    )


@dataclass
class ConnectorAllocationView:
    """How screens and exports show a connector allocation."""

    code: str
    name: str
    phone: str
    threshold: str
    row_count: str
    segment: str
    channel_text: str
    retries: str
    status_label: str


def to_connector_allocation_view(item: ConnectorAllocation) -> ConnectorAllocationView:
    return ConnectorAllocationView(
        code=item.code,
        name=item.name,
        phone=item.phone,
        threshold=format(item.threshold, ".2f"),
        row_count=str(item.row_count),
        segment=truncate(item.segment, 80),
        channel_text=truncate(item.channel, 64),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_connector_allocation_views(items: list[ConnectorAllocation]) -> list[ConnectorAllocationView]:
    views: list[ConnectorAllocationView] = []
    for item in items:
        views.append(to_connector_allocation_view(item))
    return views


def sum_connector_allocation_view(view: ConnectorAllocationView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_row_count = int(view.row_count)
    parsed_retries = int(view.retries)
    return parsed_threshold + float(parsed_row_count) + float(parsed_retries)


def connector_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def connector_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_connector_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_connector_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
