"""Capped connector thresholds: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedConnectorThresholdStatus(StrEnum):
    """Where a capped connector threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedConnectorThreshold:
    """A capped connector threshold. Its code is unique within a tenant."""

    code: str
    label: str
    capacity: int
    channel: str
    sequence: int
    unit: str
    ceiling: float
    limit: int
    archived: bool
    status: CappedConnectorThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConnectorThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedConnectorThresholdStatus) -> bool:
        match self.status:
            case CappedConnectorThresholdStatus.NEW:
                match next_:
                    case CappedConnectorThresholdStatus.QUEUED | CappedConnectorThresholdStatus.FAILED:
                        return True
                return False
            case CappedConnectorThresholdStatus.QUEUED:
                match next_:
                    case CappedConnectorThresholdStatus.DONE | CappedConnectorThresholdStatus.FAILED:
                        return True
                return False
            case CappedConnectorThresholdStatus.RUNNING:
                return next_ == CappedConnectorThresholdStatus.DONE or next_ == CappedConnectorThresholdStatus.FAILED
            case CappedConnectorThresholdStatus.DONE:
                return next_ == CappedConnectorThresholdStatus.FAILED
        return False

    def move_to(self, next_: CappedConnectorThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped connector threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped connector threshold'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.sequence) + float(self.limit), 2)

    def copy(self) -> CappedConnectorThreshold:
        return CappedConnectorThreshold(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            channel=self.channel,
            sequence=self.sequence,
            unit=self.unit,
            ceiling=self.ceiling,
            limit=self.limit,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_connector_threshold(code: str, label: str) -> CappedConnectorThreshold:
    """Starts a capped connector threshold in status new."""
    return CappedConnectorThreshold(
        code=code,
        label=label,
        capacity=0,
        channel="",
        sequence=0,
        unit="",
        ceiling=0.0,
        limit=0,
        archived=False,
        status=CappedConnectorThresholdStatus.NEW,
    )


class CappedConnectorThresholdRule(Protocol):
    """A rule a capped connector threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedConnectorThreshold) -> list[str]: ...


@dataclass
class CappedConnectorThresholdCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CappedConnectorThreshold) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedConnectorThresholdRequiredUnitRule:
    message: str

    def check(self, item: CappedConnectorThreshold) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConnectorThresholdAllowedChannelRule:
    allowed: list[str]

    def check(self, item: CappedConnectorThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class CappedConnectorThresholdCodeLengthRule:
    max_length: int

    def check(self, item: CappedConnectorThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedConnectorThresholdUnitLengthRule:
    max_length: int

    def check(self, item: CappedConnectorThreshold) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedConnectorThresholdRequiredLabelRule:
    message: str

    def check(self, item: CappedConnectorThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConnectorThresholdValidator:
    """Runs every rule of a capped connector threshold."""

    rules: list[CappedConnectorThresholdRule]

    def validate(self, item: CappedConnectorThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedConnectorThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConnectorThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_connector_threshold_validator() -> CappedConnectorThresholdValidator:
    return CappedConnectorThresholdValidator(
        rules=[CappedConnectorThresholdCeilingRangeRule(min=9.7, max=4779.0), CappedConnectorThresholdRequiredUnitRule(message="capped connector threshold needs an entry"), CappedConnectorThresholdAllowedChannelRule(allowed=["weighted"]), CappedConnectorThresholdCodeLengthRule(max_length=3600), CappedConnectorThresholdUnitLengthRule(max_length=86400), CappedConnectorThresholdRequiredLabelRule(message="capped connector threshold needs an entry")],
    )


class CappedConnectorThresholdFactor(Protocol):
    """One step of the capped connector threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedConnectorThreshold, value: float) -> float: ...


@dataclass
class CapCappedConnectorThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedConnectorThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedConnectorThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedConnectorThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCappedConnectorThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedConnectorThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedConnectorThresholdEngine:
    """Runs the capped connector threshold steps in order and keeps a trace of each."""

    steps: list[CappedConnectorThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedConnectorThreshold) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[CappedConnectorThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_connector_threshold_engine() -> CappedConnectorThresholdEngine:
    return CappedConnectorThresholdEngine(
        steps=[CapCappedConnectorThresholdAdjuster(cap=17680.0), RoundingCappedConnectorThresholdAdjuster(step=0.1), MinimumCappedConnectorThresholdAdjuster(minimum=5.9)],
        trace=[],
        floor=3.8,
        ceiling=76577.6,
    )


@dataclass
class CappedConnectorThresholdView:
    """How screens and exports show a capped connector threshold."""

    code: str
    label: str
    capacity_text: str
    channel: str
    sequence: str
    unit: str
    ceiling_text: str
    limit: str
    archived: str
    status_label: str


def to_capped_connector_threshold_view(item: CappedConnectorThreshold) -> CappedConnectorThresholdView:
    return CappedConnectorThresholdView(
        code=item.code,
        label=truncate(item.label, 64),
        capacity_text=str(item.capacity),
        channel=item.channel,
        sequence=str(item.sequence),
        unit=item.unit,
        ceiling_text=format(item.ceiling, ".2f"),
        limit=str(item.limit),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_connector_threshold_views(
    items: list[CappedConnectorThreshold],
) -> list[CappedConnectorThresholdView]:
    views: list[CappedConnectorThresholdView] = []
    for item in items:
        views.append(to_capped_connector_threshold_view(item))
    return views


def sum_capped_connector_threshold_view(view: CappedConnectorThresholdView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_sequence = int(view.sequence)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_capacity) + float(parsed_sequence) + parsed_ceiling


def capped_connector_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8021.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8021.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_connector_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_capped_connector_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-connector-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
