"""Legacy connector checkpoints: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.run_profile.scheduled_sync_run_slot import scheduled_sync_run_slot_bucket
from acme_data.domains.ingestion.sync_run.run_profile.sync_run_assignment import SyncRunAssignment
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class LegacyConnectorCheckpointStatus(StrEnum):
    """Where a legacy connector checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyConnectorCheckpoint:
    """A legacy connector checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    starts_at: int
    schema_version: int
    archived: bool
    job_id: str
    attributes: dict[str, str]
    currency: str
    status: LegacyConnectorCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConnectorCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyConnectorCheckpointStatus) -> bool:
        match self.status:
            case LegacyConnectorCheckpointStatus.PLANNED:
                match next_:
                    case LegacyConnectorCheckpointStatus.CANCELLED:
                        return True
                return False
            case LegacyConnectorCheckpointStatus.SCHEDULED:
                return next_ == LegacyConnectorCheckpointStatus.IN_PROGRESS or next_ == LegacyConnectorCheckpointStatus.CANCELLED
            case LegacyConnectorCheckpointStatus.IN_PROGRESS:
                return next_ == LegacyConnectorCheckpointStatus.COMPLETED or next_ == LegacyConnectorCheckpointStatus.CANCELLED
            case LegacyConnectorCheckpointStatus.COMPLETED:
                return next_ == LegacyConnectorCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyConnectorCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy connector checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.starts_at) - float(self.schema_version), 2)

    def copy(self) -> LegacyConnectorCheckpoint:
        return LegacyConnectorCheckpoint(
            code=self.code,
            title=self.title,
            channel=self.channel,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            archived=self.archived,
            job_id=self.job_id,
            attributes=self.attributes,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_connector_checkpoint(code: str, title: str) -> LegacyConnectorCheckpoint:
    """Starts a legacy connector checkpoint in status planned."""
    return LegacyConnectorCheckpoint(
        code=code,
        title=title,
        channel="",
        starts_at=0,
        schema_version=0,
        archived=False,
        job_id="",
        attributes={},
        currency="",
        status=LegacyConnectorCheckpointStatus.PLANNED,
    )


class LegacyConnectorCheckpointRule(Protocol):
    """A rule a legacy connector checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConnectorCheckpoint) -> list[str]: ...


@dataclass
class LegacyConnectorCheckpointRequiredJobIdRule:
    message: str

    def check(self, item: LegacyConnectorCheckpoint) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConnectorCheckpointChannelLengthRule:
    max_length: int

    def check(self, item: LegacyConnectorCheckpoint) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConnectorCheckpointSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyConnectorCheckpoint) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConnectorCheckpointValidator:
    """Runs every rule of a legacy connector checkpoint."""

    rules: list[LegacyConnectorCheckpointRule]

    def validate(self, item: LegacyConnectorCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyConnectorCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConnectorCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_connector_checkpoint_validator() -> LegacyConnectorCheckpointValidator:
    return LegacyConnectorCheckpointValidator(
        rules=[LegacyConnectorCheckpointRequiredJobIdRule(message="legacy connector checkpoint needs a value"), LegacyConnectorCheckpointChannelLengthRule(max_length=16), LegacyConnectorCheckpointSchemaVersionRangeRule(min=255, max=1000)],
    )


class LegacyConnectorCheckpointModifier(Protocol):
    """One step of the legacy connector checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConnectorCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedLegacyConnectorCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyConnectorCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyConnectorCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyConnectorCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelLegacyConnectorCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LegacyConnectorCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyConnectorCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyConnectorCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyConnectorCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyConnectorCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyConnectorCheckpointEngine:
    """Runs the legacy connector checkpoint steps in order and keeps a trace of each."""

    steps: list[LegacyConnectorCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyConnectorCheckpoint) -> float:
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

    def evaluate_all(self, items: list[LegacyConnectorCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_connector_checkpoint_engine(flags: Registry) -> LegacyConnectorCheckpointEngine:
    return LegacyConnectorCheckpointEngine(
        steps=[FlaggedLegacyConnectorCheckpointAdjuster(flags=flags, flag="legacy-connector-checkpoint-batched", percent=6.8), MinimumLegacyConnectorCheckpointAdjuster(minimum=4.6), ChannelLegacyConnectorCheckpointAdjuster(factors={"east": 0.77, "south": 1.1}), PercentLegacyConnectorCheckpointAdjuster(percent=-21.3), TieredLegacyConnectorCheckpointAdjuster(bounds=[3767.0, 9635.0], rates=[1.19, 1.07])],
        trace=[],
        floor=3.2,
        ceiling=70290.4,
    )


def normalize_legacy_connector_checkpoint_code(code: str) -> str:
    """Puts a legacy connector checkpoint code in its canonical LCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCC-"):
        return clean
    return f"LCC-{clean.replace(' ', '-')}"


def legacy_connector_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78906.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78906.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_connector_checkpoint(score: float) -> str:
    """Names the band a legacy connector checkpoint score falls in."""
    if score < 20.3:
        return "critical"
    if score < 25.3:
        return "minimal"
    if score < 75.7:
        return "low"
    return "high"


def summarize_sync_run_assignments_for_checkpoint(items: list[SyncRunAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_legacy_connector_checkpoints_from_assignment(
    items: list[SyncRunAssignment],
) -> list[LegacyConnectorCheckpoint]:
    out: list[LegacyConnectorCheckpoint] = []
    for item in items:
        derived = new_legacy_connector_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_legacy_connector_checkpoint(item: LegacyConnectorCheckpoint) -> str:
    return scheduled_sync_run_slot_bucket(item.effective_volume())
