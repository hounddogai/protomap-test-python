"""Snapshot requests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotRequestStatus(StrEnum):
    """Where a snapshot request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SnapshotRequest:
    """The record of a snapshot request and its current status."""

    code: str
    name: str
    accuracy: float
    timezone: str
    tags: list[str]
    capacity: int
    owner_team: str
    watermark: int
    status: SnapshotRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SnapshotRequestStatus) -> bool:
        match self.status:
            case SnapshotRequestStatus.IDLE:
                return next_ == SnapshotRequestStatus.WARMING or next_ == SnapshotRequestStatus.READY
            case SnapshotRequestStatus.WARMING:
                return next_ == SnapshotRequestStatus.READY or next_ == SnapshotRequestStatus.STOPPED
            case SnapshotRequestStatus.READY:
                match next_:
                    case SnapshotRequestStatus.STOPPED:
                        return True
                return False
            case SnapshotRequestStatus.DRAINING:
                match next_:
                    case SnapshotRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.accuracy + float(self.capacity), 2)

    def copy(self) -> SnapshotRequest:
        return SnapshotRequest(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            timezone=self.timezone,
            tags=self.tags,
            capacity=self.capacity,
            owner_team=self.owner_team,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_snapshot_request(code: str, name: str) -> SnapshotRequest:
    """Starts a snapshot request in status idle."""
    return SnapshotRequest(
        code=code,
        name=name,
        accuracy=0.0,
        timezone="",
        tags=[],
        capacity=0,
        owner_team="",
        watermark=0,
        status=SnapshotRequestStatus.IDLE,
    )


class SnapshotRequestRule(Protocol):
    """A rule a snapshot request must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotRequest) -> list[str]: ...


@dataclass
class SnapshotRequestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: SnapshotRequest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotRequestNameLengthRule:
    max_length: int

    def check(self, item: SnapshotRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotRequestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotRequest) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotRequestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotRequest) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class SnapshotRequestCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotRequestValidator:
    """Runs every rule of a snapshot request."""

    rules: list[SnapshotRequestRule]

    def validate(self, item: SnapshotRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_request_validator() -> SnapshotRequestValidator:
    return SnapshotRequestValidator(
        rules=[SnapshotRequestOwnerTeamLengthRule(max_length=86400), SnapshotRequestNameLengthRule(max_length=80), SnapshotRequestCapacityRangeRule(min=120, max=1000), SnapshotRequestAccuracyRangeRule(min=9.7, max=1450.2), SnapshotRequestCodePrefixRule(prefix="ACM")],
    )


class SnapshotRequestAdjuster(Protocol):
    """One step of the snapshot request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotRequest, value: float) -> float: ...


@dataclass
class SnapshotRequestCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: SnapshotRequest, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumSnapshotRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSnapshotRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamSnapshotRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: SnapshotRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSnapshotRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSnapshotRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotRequestEngine:
    """Runs the snapshot request steps in order and keeps a trace of each."""

    steps: list[SnapshotRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SnapshotRequest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[SnapshotRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_snapshot_request_engine() -> SnapshotRequestEngine:
    return SnapshotRequestEngine(
        steps=[SnapshotRequestCapacityOffsetAdjuster(weight=1.93), MinimumSnapshotRequestAdjuster(minimum=32.5), RoundingSnapshotRequestAdjuster(step=1.0), OwnerTeamSnapshotRequestAdjuster(factors={"south": 1.32, "north": 0.74}), CapSnapshotRequestAdjuster(cap=45831.0), PercentSnapshotRequestAdjuster(percent=19.0)],
        trace=[],
        floor=3.6,
        ceiling=29408.5,
    )


@dataclass
class SnapshotRequestView:
    """How screens and exports show a snapshot request."""

    code: str
    name_text: str
    accuracy: str
    timezone: str
    capacity_text: str
    owner_team_text: str
    watermark: str
    status_label: str


def to_snapshot_request_view(item: SnapshotRequest) -> SnapshotRequestView:
    return SnapshotRequestView(
        code=item.code,
        name_text=item.name,
        accuracy=format(item.accuracy, ".2f"),
        timezone=truncate(item.timezone, 120),
        capacity_text=str(item.capacity),
        owner_team_text=item.owner_team,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_request_views(items: list[SnapshotRequest]) -> list[SnapshotRequestView]:
    views: list[SnapshotRequestView] = []
    for item in items:
        views.append(to_snapshot_request_view(item))
    return views


def sum_snapshot_request_view(view: SnapshotRequestView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_capacity = int(view.capacity_text)
    parsed_watermark = int(view.watermark)
    return parsed_accuracy + float(parsed_capacity) + float(parsed_watermark)


@dataclass
class SnapshotRequestReport:
    """Totals of snapshot requests by owner team."""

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


def build_snapshot_request_report(title: str, items: list[SnapshotRequest], clock: Clock) -> SnapshotRequestReport:
    groups: dict[str, list[SnapshotRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return SnapshotRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_snapshot_request(score: float) -> str:
    """Names the band a snapshot request score falls in."""
    if score < 19.8:
        return "watch"
    if score < 43.8:
        return "critical"
    return "elevated"


def snapshot_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
