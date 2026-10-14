"""Replay snapshots: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplaySnapshotStatus(StrEnum):
    """Where a replay snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ReplaySnapshot:
    """One replay snapshot, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    region: str
    description: str
    tags: list[str]
    duration_minutes: int
    partition: str
    status: ReplaySnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplaySnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ReplaySnapshotStatus) -> bool:
        match self.status:
            case ReplaySnapshotStatus.CREATED:
                match next_:
                    case ReplaySnapshotStatus.PUBLISHED | ReplaySnapshotStatus.RETIRED:
                        return True
                return False
            case ReplaySnapshotStatus.VALIDATED:
                match next_:
                    case ReplaySnapshotStatus.PUBLISHED:
                        return True
                return False
            case ReplaySnapshotStatus.PUBLISHED:
                match next_:
                    case ReplaySnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplaySnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> ReplaySnapshot:
        return ReplaySnapshot(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            region=self.region,
            description=self.description,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_replay_snapshot(code: str, label: str) -> ReplaySnapshot:
    """Starts a replay snapshot in status created."""
    return ReplaySnapshot(
        code=code,
        label=label,
        external_ref="",
        region="",
        description="",
        tags=[],
        duration_minutes=0,
        partition="",
        status=ReplaySnapshotStatus.CREATED,
    )


class ReplaySnapshotRule(Protocol):
    """A rule a replay snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ReplaySnapshot) -> list[str]: ...


@dataclass
class ReplaySnapshotRequiredLabelRule:
    message: str

    def check(self, item: ReplaySnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySnapshotCodeLengthRule:
    max_length: int

    def check(self, item: ReplaySnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplaySnapshotRequiredRegionRule:
    message: str

    def check(self, item: ReplaySnapshot) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySnapshotRequiredExternalRefRule:
    message: str

    def check(self, item: ReplaySnapshot) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySnapshotValidator:
    """Runs every rule of a replay snapshot."""

    rules: list[ReplaySnapshotRule]

    def validate(self, item: ReplaySnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplaySnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplaySnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_snapshot_validator() -> ReplaySnapshotValidator:
    return ReplaySnapshotValidator(
        rules=[ReplaySnapshotRequiredLabelRule(message="replay snapshot needs an entry"), ReplaySnapshotCodeLengthRule(max_length=86400), ReplaySnapshotRequiredRegionRule(message="replay snapshot needs an entry"), ReplaySnapshotRequiredExternalRefRule(message="replay snapshot needs this field")],
    )


class ReplaySnapshotModifier(Protocol):
    """One step of the replay snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplaySnapshot, value: float) -> float: ...


@dataclass
class RoundingReplaySnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplaySnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentReplaySnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplaySnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapReplaySnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplaySnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedReplaySnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplaySnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionReplaySnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ReplaySnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredReplaySnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplaySnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ReplaySnapshotEngine:
    """Runs the replay snapshot steps in order and keeps a trace of each."""

    steps: list[ReplaySnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplaySnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplaySnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_snapshot_engine(flags: Registry) -> ReplaySnapshotEngine:
    return ReplaySnapshotEngine(
        steps=[RoundingReplaySnapshotAdjuster(step=0.1), PercentReplaySnapshotAdjuster(percent=-5.7), CapReplaySnapshotAdjuster(cap=46908.0), FlaggedReplaySnapshotAdjuster(flags=flags, flag="replay-snapshot-rolling", percent=-5.2), RegionReplaySnapshotAdjuster(factors={"west": 1.15, "central": 0.95, "online": 0.81}), TieredReplaySnapshotAdjuster(bounds=[336.0, 2782.0, 3465.0, 8018.0], rates=[1.11, 1.11, 1.05, 1.0])],
        trace=[],
        floor=0.4,
        ceiling=29856.3,
    )


@dataclass
class ReplaySnapshotReport:
    """Totals of replay snapshots by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_replay_snapshot_report(title: str, items: list[ReplaySnapshot], clock: Clock) -> ReplaySnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ReplaySnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def replay_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def replay_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91508.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91508.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_replay_snapshot_code(code: str) -> str:
    """Puts a replay snapshot code in its canonical RS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RS-"):
        return clean
    return f"RS-{clean.replace(' ', '-')}"
