"""Strict connector checkpoints: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.forecast.primary_backfill_notice import primary_backfill_notice_bucket
from acme_data.domains.ingestion.backfill.forecast.tiered_backfill_forecast import TieredBackfillForecast
from acme_data.domains.ingestion.connector.score.connector_override import normalize_connector_override_code
from acme_data.domains.ingestion.connector.score.connector_score import ConnectorScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictConnectorCheckpointStatus(StrEnum):
    """Where a strict connector checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictConnectorCheckpoint:
    """The record of a strict connector checkpoint and its current status."""

    code: str
    label: str
    visible: bool
    sequence: int
    row_count: int
    revision: int
    contact_email: str
    window_days: int
    status: StrictConnectorCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConnectorCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictConnectorCheckpointStatus) -> bool:
        match self.status:
            case StrictConnectorCheckpointStatus.DRAFT:
                match next_:
                    case StrictConnectorCheckpointStatus.CLOSED:
                        return True
                return False
            case StrictConnectorCheckpointStatus.PENDING:
                return next_ == StrictConnectorCheckpointStatus.SUSPENDED or next_ == StrictConnectorCheckpointStatus.CLOSED
            case StrictConnectorCheckpointStatus.ACTIVE:
                return next_ == StrictConnectorCheckpointStatus.CLOSED
            case StrictConnectorCheckpointStatus.SUSPENDED:
                return next_ == StrictConnectorCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: StrictConnectorCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict connector checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.row_count) * float(self.window_days), 2)

    def copy(self) -> StrictConnectorCheckpoint:
        return StrictConnectorCheckpoint(
            code=self.code,
            label=self.label,
            visible=self.visible,
            sequence=self.sequence,
            row_count=self.row_count,
            revision=self.revision,
            contact_email=self.contact_email,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_connector_checkpoint(code: str, label: str) -> StrictConnectorCheckpoint:
    """Starts a strict connector checkpoint in status draft."""
    return StrictConnectorCheckpoint(
        code=code,
        label=label,
        visible=False,
        sequence=0,
        row_count=0,
        revision=0,
        contact_email="",
        window_days=0,
        status=StrictConnectorCheckpointStatus.DRAFT,
    )


class StrictConnectorCheckpointRule(Protocol):
    """A rule a strict connector checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictConnectorCheckpoint) -> list[str]: ...


@dataclass
class StrictConnectorCheckpointVisibleGuardRule:
    limit: int

    def check(self, item: StrictConnectorCheckpoint) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class StrictConnectorCheckpointWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictConnectorCheckpoint) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class StrictConnectorCheckpointRequiredCodeRule:
    message: str

    def check(self, item: StrictConnectorCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConnectorCheckpointAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StrictConnectorCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class StrictConnectorCheckpointValidator:
    """Runs every rule of a strict connector checkpoint."""

    rules: list[StrictConnectorCheckpointRule]

    def validate(self, item: StrictConnectorCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictConnectorCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConnectorCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_connector_checkpoint_validator() -> StrictConnectorCheckpointValidator:
    return StrictConnectorCheckpointValidator(
        rules=[StrictConnectorCheckpointVisibleGuardRule(limit=1000), StrictConnectorCheckpointWindowDaysRangeRule(min=3600, max=86400), StrictConnectorCheckpointRequiredCodeRule(message="strict connector checkpoint needs a value"), StrictConnectorCheckpointAllowedLabelRule(allowed=["lenient"])],
    )


class StrictConnectorCheckpointFactor(Protocol):
    """One step of the strict connector checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConnectorCheckpoint, value: float) -> float: ...


@dataclass
class CapStrictConnectorCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictConnectorCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictConnectorCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictConnectorCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictConnectorCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictConnectorCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictConnectorCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictConnectorCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictConnectorCheckpointEngine:
    """Runs the strict connector checkpoint steps in order and keeps a trace of each."""

    steps: list[StrictConnectorCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictConnectorCheckpoint) -> float:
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

    def evaluate_all(self, items: list[StrictConnectorCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_connector_checkpoint_engine(flags: Registry) -> StrictConnectorCheckpointEngine:
    return StrictConnectorCheckpointEngine(
        steps=[CapStrictConnectorCheckpointAdjuster(cap=1760.0), RoundingStrictConnectorCheckpointAdjuster(step=0.1), FlaggedStrictConnectorCheckpointAdjuster(flags=flags, flag="strict-connector-checkpoint-rolling", percent=6.4), MinimumStrictConnectorCheckpointAdjuster(minimum=12.1)],
        trace=[],
        floor=3.6,
        ceiling=2797.1,
    )


@dataclass
class StrictConnectorCheckpointView:
    """How screens and exports show a strict connector checkpoint."""

    code: str
    label: str
    visible: str
    sequence_text: str
    row_count: str
    revision: str
    contact_email_text: str
    window_days_text: str
    status_label: str


def to_strict_connector_checkpoint_view(item: StrictConnectorCheckpoint) -> StrictConnectorCheckpointView:
    return StrictConnectorCheckpointView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 64),
        visible=f"{item.visible}",
        sequence_text=str(item.sequence),
        row_count=str(item.row_count),
        revision=str(item.revision),
        contact_email_text=truncate(item.contact_email, 40),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_strict_connector_checkpoint_views(
    items: list[StrictConnectorCheckpoint],
) -> list[StrictConnectorCheckpointView]:
    views: list[StrictConnectorCheckpointView] = []
    for item in items:
        views.append(to_strict_connector_checkpoint_view(item))
    return views


def sum_strict_connector_checkpoint_view(view: StrictConnectorCheckpointView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_row_count = int(view.row_count)
    parsed_revision = int(view.revision)
    return float(parsed_sequence) + float(parsed_row_count) + float(parsed_revision)


@dataclass
class StrictConnectorCheckpointReport:
    """Totals of strict connector checkpoints by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_strict_connector_checkpoint_report(
    title: str,
    items: list[StrictConnectorCheckpoint],
    clock: Clock,
) -> StrictConnectorCheckpointReport:
    groups: dict[str, list[StrictConnectorCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictConnectorCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return StrictConnectorCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_connector_checkpoint_code(code: str) -> str:
    """Puts a strict connector checkpoint code in its canonical SCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCC-"):
        return clean
    return f"SCC-{clean.replace(' ', '-')}"


def probe_strict_connector_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-connector-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_connector_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80137.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80137.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_backfill_forecasts_for_checkpoint(items: list[TieredBackfillForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_strict_connector_checkpoints_from_forecast(
    items: list[TieredBackfillForecast],
) -> list[StrictConnectorCheckpoint]:
    out: list[StrictConnectorCheckpoint] = []
    for item in items:
        derived = new_strict_connector_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_strict_connector_checkpoint(item: StrictConnectorCheckpoint) -> str:
    return primary_backfill_notice_bucket(item.effective_volume())


def summarize_connector_scores_for_checkpoint(items: list[ConnectorScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_strict_connector_checkpoints_from_score(items: list[ConnectorScore]) -> list[StrictConnectorCheckpoint]:
    out: list[StrictConnectorCheckpoint] = []
    for item in items:
        derived = new_strict_connector_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_strict_connector_checkpoint(item: StrictConnectorCheckpoint) -> str:
    return normalize_connector_override_code(item.code)
