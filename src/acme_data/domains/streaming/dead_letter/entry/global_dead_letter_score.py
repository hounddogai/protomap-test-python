"""Global dead letter scores: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.claim.schema_record import classify_schema_record
from acme_data.domains.streaming.schema.claim.schema_snapshot import SchemaSnapshot
from acme_data.domains.streaming.topic.bundle.topic_bundle import classify_topic_bundle
from acme_data.domains.streaming.topic.bundle.topic_checkpoint import TopicCheckpoint
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalDeadLetterScoreStatus(StrEnum):
    """Where a global dead letter score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalDeadLetterScore:
    """A global dead letter score as the dead letter team keeps it."""

    code: str
    name: str
    partition: str
    column: str
    freshness_hours: int
    approved: bool
    region: str
    label: str
    status: GlobalDeadLetterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterScoreStatus) -> bool:
        match self.status:
            case GlobalDeadLetterScoreStatus.PLANNED:
                match next_:
                    case GlobalDeadLetterScoreStatus.SCHEDULED:
                        return True
                return False
            case GlobalDeadLetterScoreStatus.SCHEDULED:
                match next_:
                    case GlobalDeadLetterScoreStatus.IN_PROGRESS | GlobalDeadLetterScoreStatus.COMPLETED:
                        return True
                return False
            case GlobalDeadLetterScoreStatus.IN_PROGRESS:
                match next_:
                    case GlobalDeadLetterScoreStatus.COMPLETED:
                        return True
                return False
            case GlobalDeadLetterScoreStatus.COMPLETED:
                match next_:
                    case GlobalDeadLetterScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeadLetterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> GlobalDeadLetterScore:
        return GlobalDeadLetterScore(
            code=self.code,
            name=self.name,
            partition=self.partition,
            column=self.column,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            region=self.region,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_dead_letter_score(code: str, name: str) -> GlobalDeadLetterScore:
    """Starts a global dead letter score in status planned."""
    return GlobalDeadLetterScore(
        code=code,
        name=name,
        partition="",
        column="",
        freshness_hours=0,
        approved=False,
        region="",
        label="",
        status=GlobalDeadLetterScoreStatus.PLANNED,
    )


class GlobalDeadLetterScoreRule(Protocol):
    """A rule a global dead letter score must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterScore) -> list[str]: ...


@dataclass
class GlobalDeadLetterScoreAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalDeadLetterScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class GlobalDeadLetterScorePartitionLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterScore) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterScoreRequiredPartitionRule:
    message: str

    def check(self, item: GlobalDeadLetterScore) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterScoreValidator:
    """Runs every rule of a global dead letter score."""

    rules: list[GlobalDeadLetterScoreRule]

    def validate(self, item: GlobalDeadLetterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDeadLetterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_score_validator() -> GlobalDeadLetterScoreValidator:
    return GlobalDeadLetterScoreValidator(
        rules=[GlobalDeadLetterScoreAllowedNameRule(allowed=["adaptive", "pending", "legacy"]), GlobalDeadLetterScorePartitionLengthRule(max_length=64), GlobalDeadLetterScoreRequiredPartitionRule(message="global dead letter score needs this field")],
    )


class GlobalDeadLetterScoreStep(Protocol):
    """One step of the global dead letter score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeadLetterScore, value: float) -> float: ...


@dataclass
class PercentGlobalDeadLetterScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalDeadLetterScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalDeadLetterScoreFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: GlobalDeadLetterScore, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class RoundingGlobalDeadLetterScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeadLetterScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalDeadLetterScoreEngine:
    """Runs the global dead letter score steps in order and keeps a trace of each."""

    steps: list[GlobalDeadLetterScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalDeadLetterScore) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlobalDeadLetterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_dead_letter_score_engine() -> GlobalDeadLetterScoreEngine:
    return GlobalDeadLetterScoreEngine(
        steps=[PercentGlobalDeadLetterScoreAdjuster(percent=10.2), GlobalDeadLetterScoreFreshnessHoursOffsetAdjuster(weight=0.14), RoundingGlobalDeadLetterScoreAdjuster(step=0.25)],
        trace=[],
        floor=4.6,
        ceiling=4997.1,
    )


@dataclass
class GlobalDeadLetterScoreView:
    """How screens and exports show a global dead letter score."""

    code: str
    name: str
    partition_text: str
    column: str
    freshness_hours_text: str
    approved: str
    region_text: str
    label_text: str
    status_label: str


def to_global_dead_letter_score_view(item: GlobalDeadLetterScore) -> GlobalDeadLetterScoreView:
    return GlobalDeadLetterScoreView(
        code=item.code,
        name=item.name,
        partition_text=item.partition,
        column=item.column,
        freshness_hours_text=str(item.freshness_hours),
        approved=f"{item.approved}",
        region_text=truncate(item.region, 80),
        label_text=truncate(item.label, 64),
        status_label=f"{item.status}".upper(),
    )


def to_global_dead_letter_score_views(items: list[GlobalDeadLetterScore]) -> list[GlobalDeadLetterScoreView]:
    views: list[GlobalDeadLetterScoreView] = []
    for item in items:
        views.append(to_global_dead_letter_score_view(item))
    return views


def sum_global_dead_letter_score_view(view: GlobalDeadLetterScoreView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_freshness_hours)


def global_dead_letter_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_dead_letter_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42221.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42221.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_dead_letter_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-dead-letter-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_topic_checkpoints_for_score(items: list[TopicCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_global_dead_letter_scores_from_checkpoint(items: list[TopicCheckpoint]) -> list[GlobalDeadLetterScore]:
    out: list[GlobalDeadLetterScore] = []
    for item in items:
        derived = new_global_dead_letter_score(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_global_dead_letter_score(item: GlobalDeadLetterScore) -> str:
    return classify_topic_bundle(item.measured_value())


def summarize_schema_snapshots_for_score(items: list[SchemaSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_global_dead_letter_scores_from_snapshot(items: list[SchemaSnapshot]) -> list[GlobalDeadLetterScore]:
    out: list[GlobalDeadLetterScore] = []
    for item in items:
        derived = new_global_dead_letter_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_global_dead_letter_score(item: GlobalDeadLetterScore) -> str:
    return classify_schema_record(item.measured_value())
