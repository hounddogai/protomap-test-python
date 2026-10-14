"""Batched check run segments: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedCheckRunSegmentStatus(StrEnum):
    """Where a batched check run segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedCheckRunSegment:
    """A batched check run segment as the check run team keeps it."""

    code: str
    label: str
    rate: float
    pinned: bool
    owner_team: str
    contact_email: str
    country: str
    ceiling: float
    model_id: str
    ends_at: int
    watermark: int
    status: BatchedCheckRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCheckRunSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedCheckRunSegmentStatus) -> bool:
        match self.status:
            case BatchedCheckRunSegmentStatus.NEW:
                match next_:
                    case BatchedCheckRunSegmentStatus.FAILED:
                        return True
                return False
            case BatchedCheckRunSegmentStatus.QUEUED:
                return next_ == BatchedCheckRunSegmentStatus.FAILED
            case BatchedCheckRunSegmentStatus.RUNNING:
                match next_:
                    case BatchedCheckRunSegmentStatus.DONE | BatchedCheckRunSegmentStatus.FAILED:
                        return True
                return False
            case BatchedCheckRunSegmentStatus.DONE:
                match next_:
                    case BatchedCheckRunSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedCheckRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched check run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched check run segment'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.ends_at) - self.rate, 2)

    def copy(self) -> BatchedCheckRunSegment:
        return BatchedCheckRunSegment(
            code=self.code,
            label=self.label,
            rate=self.rate,
            pinned=self.pinned,
            owner_team=self.owner_team,
            contact_email=self.contact_email,
            country=self.country,
            ceiling=self.ceiling,
            model_id=self.model_id,
            ends_at=self.ends_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_check_run_segment(code: str, label: str) -> BatchedCheckRunSegment:
    """Starts a batched check run segment in status new."""
    return BatchedCheckRunSegment(
        code=code,
        label=label,
        rate=0.0,
        pinned=False,
        owner_team="",
        contact_email="",
        country="",
        ceiling=0.0,
        model_id="",
        ends_at=0,
        watermark=0,
        status=BatchedCheckRunSegmentStatus.NEW,
    )


class BatchedCheckRunSegmentRule(Protocol):
    """A rule a batched check run segment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCheckRunSegment) -> list[str]: ...


@dataclass
class BatchedCheckRunSegmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedCheckRunSegment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCheckRunSegmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: BatchedCheckRunSegment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCheckRunSegmentRequiredCodeRule:
    message: str

    def check(self, item: BatchedCheckRunSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCheckRunSegmentValidator:
    """Runs every rule of a batched check run segment."""

    rules: list[BatchedCheckRunSegmentRule]

    def validate(self, item: BatchedCheckRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCheckRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCheckRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_check_run_segment_validator() -> BatchedCheckRunSegmentValidator:
    return BatchedCheckRunSegmentValidator(
        rules=[BatchedCheckRunSegmentOwnerTeamLengthRule(max_length=3600), BatchedCheckRunSegmentRequiredOwnerTeamRule(message="batched check run segment needs a value"), BatchedCheckRunSegmentRequiredCodeRule(message="batched check run segment needs this field")],
    )


class BatchedCheckRunSegmentStep(Protocol):
    """One step of the batched check run segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCheckRunSegment, value: float) -> float: ...


@dataclass
class RoundingBatchedCheckRunSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedCheckRunSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedCheckRunSegmentCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: BatchedCheckRunSegment, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class CapBatchedCheckRunSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedCheckRunSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedCheckRunSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedCheckRunSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedCheckRunSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCheckRunSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedCheckRunSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedCheckRunSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedCheckRunSegmentEngine:
    """Runs the batched check run segment steps in order and keeps a trace of each."""

    steps: list[BatchedCheckRunSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedCheckRunSegment) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[BatchedCheckRunSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_check_run_segment_engine(flags: Registry) -> BatchedCheckRunSegmentEngine:
    return BatchedCheckRunSegmentEngine(
        steps=[RoundingBatchedCheckRunSegmentAdjuster(step=0.25), BatchedCheckRunSegmentCeilingOffsetAdjuster(weight=0.36), CapBatchedCheckRunSegmentAdjuster(cap=18929.0), FlaggedBatchedCheckRunSegmentAdjuster(flags=flags, flag="batched-check-run-segment-fallback", percent=-6.3), PercentBatchedCheckRunSegmentAdjuster(percent=-16.9), TieredBatchedCheckRunSegmentAdjuster(bounds=[405.0, 2340.0, 4622.0, 7311.0], rates=[0.9, 0.81, 1.1, 1.03])],
        trace=[],
        floor=1.5,
        ceiling=29148.7,
    )


@dataclass
class BatchedCheckRunSegmentReport:
    """Totals of batched check run segments by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_check_run_segment_report(
    title: str,
    items: list[BatchedCheckRunSegment],
    clock: Clock,
) -> BatchedCheckRunSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BatchedCheckRunSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_check_run_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_batched_check_run_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-check-run-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_check_run_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_batched_check_run_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
