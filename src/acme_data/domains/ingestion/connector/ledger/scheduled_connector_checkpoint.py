"""Scheduled connector checkpoints: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.claim.mapping_claim import MappingClaim
from acme_data.domains.ingestion.mapping.claim.mapping_plan import mapping_plan_bucket
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledConnectorCheckpointStatus(StrEnum):
    """Where a scheduled connector checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledConnectorCheckpoint:
    """One scheduled connector checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    revision: int
    locale: str
    floor_value: float
    quantity: int
    sample_rate: float
    model_id: str
    status: ScheduledConnectorCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConnectorCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledConnectorCheckpointStatus) -> bool:
        match self.status:
            case ScheduledConnectorCheckpointStatus.PROPOSED:
                return next_ == ScheduledConnectorCheckpointStatus.APPROVED
            case ScheduledConnectorCheckpointStatus.APPROVED:
                match next_:
                    case ScheduledConnectorCheckpointStatus.REJECTED | ScheduledConnectorCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledConnectorCheckpointStatus.REJECTED:
                return next_ == ScheduledConnectorCheckpointStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledConnectorCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled connector checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(float(self.quantity) * self.floor_value, 2)

    def copy(self) -> ScheduledConnectorCheckpoint:
        return ScheduledConnectorCheckpoint(
            code=self.code,
            name=self.name,
            revision=self.revision,
            locale=self.locale,
            floor_value=self.floor_value,
            quantity=self.quantity,
            sample_rate=self.sample_rate,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_connector_checkpoint(code: str, name: str) -> ScheduledConnectorCheckpoint:
    """Starts a scheduled connector checkpoint in status proposed."""
    return ScheduledConnectorCheckpoint(
        code=code,
        name=name,
        revision=0,
        locale="",
        floor_value=0.0,
        quantity=0,
        sample_rate=0.0,
        model_id="",
        status=ScheduledConnectorCheckpointStatus.PROPOSED,
    )


class ScheduledConnectorCheckpointRule(Protocol):
    """A rule a scheduled connector checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledConnectorCheckpoint) -> list[str]: ...


@dataclass
class ScheduledConnectorCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledConnectorCheckpoint) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledConnectorCheckpointRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledConnectorCheckpoint) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledConnectorCheckpointModelIdLengthRule:
    max_length: int

    def check(self, item: ScheduledConnectorCheckpoint) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledConnectorCheckpointLocaleLengthRule:
    max_length: int

    def check(self, item: ScheduledConnectorCheckpoint) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledConnectorCheckpointValidator:
    """Runs every rule of a scheduled connector checkpoint."""

    rules: list[ScheduledConnectorCheckpointRule]

    def validate(self, item: ScheduledConnectorCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledConnectorCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledConnectorCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_connector_checkpoint_validator() -> ScheduledConnectorCheckpointValidator:
    return ScheduledConnectorCheckpointValidator(
        rules=[ScheduledConnectorCheckpointQuantityRangeRule(min=16, max=1000), ScheduledConnectorCheckpointRevisionRangeRule(min=80, max=120), ScheduledConnectorCheckpointModelIdLengthRule(max_length=3600), ScheduledConnectorCheckpointLocaleLengthRule(max_length=80)],
    )


class ScheduledConnectorCheckpointModifier(Protocol):
    """One step of the scheduled connector checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledConnectorCheckpoint, value: float) -> float: ...


@dataclass
class PercentScheduledConnectorCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledConnectorCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledConnectorCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledConnectorCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledConnectorCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledConnectorCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledConnectorCheckpointEngine:
    """Runs the scheduled connector checkpoint steps in order and keeps a trace of each."""

    steps: list[ScheduledConnectorCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledConnectorCheckpoint) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ScheduledConnectorCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_connector_checkpoint_engine(flags: Registry) -> ScheduledConnectorCheckpointEngine:
    return ScheduledConnectorCheckpointEngine(
        steps=[PercentScheduledConnectorCheckpointAdjuster(percent=8.0), CapScheduledConnectorCheckpointAdjuster(cap=21943.0), FlaggedScheduledConnectorCheckpointAdjuster(flags=flags, flag="scheduled-connector-checkpoint-seasonal", percent=-9.6)],
        trace=[],
        floor=0.5,
        ceiling=1782.9,
    )


def probe_scheduled_connector_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-connector-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_connector_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_mapping_claims_for_checkpoint(items: list[MappingClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_scheduled_connector_checkpoints_from_claim(
    items: list[MappingClaim],
) -> list[ScheduledConnectorCheckpoint]:
    out: list[ScheduledConnectorCheckpoint] = []
    for item in items:
        derived = new_scheduled_connector_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_scheduled_connector_checkpoint(item: ScheduledConnectorCheckpoint) -> str:
    return mapping_plan_bucket(item.adjusted_total())
