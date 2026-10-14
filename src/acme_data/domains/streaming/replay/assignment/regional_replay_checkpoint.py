"""Regional replay checkpoints: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.rule.schema_review import normalize_schema_review_code
from acme_data.domains.streaming.schema.rule.schema_rollup import SchemaRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalReplayCheckpointStatus(StrEnum):
    """Where a regional replay checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalReplayCheckpoint:
    """A regional replay checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    name: str
    partition: str
    owner_id: str
    batch_size: int
    status: RegionalReplayCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayCheckpointStatus) -> bool:
        match self.status:
            case RegionalReplayCheckpointStatus.PROPOSED:
                match next_:
                    case RegionalReplayCheckpointStatus.REJECTED:
                        return True
                return False
            case RegionalReplayCheckpointStatus.APPROVED:
                return next_ == RegionalReplayCheckpointStatus.REJECTED or next_ == RegionalReplayCheckpointStatus.WITHDRAWN
            case RegionalReplayCheckpointStatus.REJECTED:
                match next_:
                    case RegionalReplayCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalReplayCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.null_ratio + float(self.batch_size), 2)

    def copy(self) -> RegionalReplayCheckpoint:
        return RegionalReplayCheckpoint(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            name=self.name,
            partition=self.partition,
            owner_id=self.owner_id,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_replay_checkpoint(code: str, title: str) -> RegionalReplayCheckpoint:
    """Starts a regional replay checkpoint in status proposed."""
    return RegionalReplayCheckpoint(
        code=code,
        title=title,
        null_ratio=0.0,
        name="",
        partition="",
        owner_id="",
        batch_size=0,
        status=RegionalReplayCheckpointStatus.PROPOSED,
    )


class RegionalReplayCheckpointRule(Protocol):
    """A rule a regional replay checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RegionalReplayCheckpoint) -> list[str]: ...


@dataclass
class RegionalReplayCheckpointNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalReplayCheckpoint) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class RegionalReplayCheckpointPartitionLengthRule:
    max_length: int

    def check(self, item: RegionalReplayCheckpoint) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayCheckpointRequiredTitleRule:
    message: str

    def check(self, item: RegionalReplayCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayCheckpointBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RegionalReplayCheckpoint) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalReplayCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: RegionalReplayCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: RegionalReplayCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalReplayCheckpointValidator:
    """Runs every rule of a regional replay checkpoint."""

    rules: list[RegionalReplayCheckpointRule]

    def validate(self, item: RegionalReplayCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalReplayCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalReplayCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_replay_checkpoint_validator() -> RegionalReplayCheckpointValidator:
    return RegionalReplayCheckpointValidator(
        rules=[RegionalReplayCheckpointNullRatioRangeRule(min=6.3, max=3319.8), RegionalReplayCheckpointPartitionLengthRule(max_length=255), RegionalReplayCheckpointRequiredTitleRule(message="regional replay checkpoint needs an entry"), RegionalReplayCheckpointBatchSizeRangeRule(min=120, max=255), RegionalReplayCheckpointCodeLengthRule(max_length=86400), RegionalReplayCheckpointCodePrefixRule(prefix="X")],
    )


@dataclass
class RegionalReplayCheckpointReport:
    """Totals of regional replay checkpoints by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_regional_replay_checkpoint_report(
    title: str,
    items: list[RegionalReplayCheckpoint],
    clock: Clock,
) -> RegionalReplayCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalReplayCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_replay_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def regional_replay_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_regional_replay_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-replay-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_schema_rollups_for_checkpoint(items: list[SchemaRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_replay_checkpoints_from_rollup(items: list[SchemaRollup]) -> list[RegionalReplayCheckpoint]:
    out: list[RegionalReplayCheckpoint] = []
    for item in items:
        derived = new_regional_replay_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_regional_replay_checkpoint(item: RegionalReplayCheckpoint) -> str:
    return normalize_schema_review_code(item.code)
