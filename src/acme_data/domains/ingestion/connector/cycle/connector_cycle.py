"""Connector cycles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorCycleStatus(StrEnum):
    """Where a connector cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConnectorCycle:
    """A connector cycle as the connector team keeps it."""

    code: str
    name: str
    expires_at: int
    reviewer: str
    ends_at: int
    job_id: str
    archived: bool
    status: ConnectorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorCycleStatus) -> bool:
        match self.status:
            case ConnectorCycleStatus.REQUESTED:
                return next_ == ConnectorCycleStatus.REVOKED
            case ConnectorCycleStatus.GRANTED:
                return next_ == ConnectorCycleStatus.REVOKED or next_ == ConnectorCycleStatus.EXPIRED
            case ConnectorCycleStatus.REVOKED:
                match next_:
                    case ConnectorCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.ends_at) + float(self.expires_at), 2)

    def copy(self) -> ConnectorCycle:
        return ConnectorCycle(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            job_id=self.job_id,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_cycle(code: str, name: str) -> ConnectorCycle:
    """Starts a connector cycle in status requested."""
    return ConnectorCycle(
        code=code,
        name=name,
        expires_at=0,
        reviewer="",
        ends_at=0,
        job_id="",
        archived=False,
        status=ConnectorCycleStatus.REQUESTED,
    )


class ConnectorCycleRule(Protocol):
    """A rule a connector cycle must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorCycle) -> list[str]: ...


@dataclass
class ConnectorCycleReviewerLengthRule:
    max_length: int

    def check(self, item: ConnectorCycle) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorCycleAllowedNameRule:
    allowed: list[str]

    def check(self, item: ConnectorCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class ConnectorCycleRequiredCodeRule:
    message: str

    def check(self, item: ConnectorCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorCycleCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorCycleNameLengthRule:
    max_length: int

    def check(self, item: ConnectorCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorCycleValidator:
    """Runs every rule of a connector cycle."""

    rules: list[ConnectorCycleRule]

    def validate(self, item: ConnectorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_cycle_validator() -> ConnectorCycleValidator:
    return ConnectorCycleValidator(
        rules=[ConnectorCycleReviewerLengthRule(max_length=64), ConnectorCycleAllowedNameRule(allowed=[]), ConnectorCycleRequiredCodeRule(message="connector cycle needs this field"), ConnectorCycleCodePrefixRule(prefix="X"), ConnectorCycleNameLengthRule(max_length=3600)],
    )


class ConnectorCycleFactor(Protocol):
    """One step of the connector cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorCycle, value: float) -> float: ...


@dataclass
class TieredConnectorCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentConnectorCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorCycleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ConnectorCycle, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumConnectorCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedConnectorCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorCycleEngine:
    """Runs the connector cycle steps in order and keeps a trace of each."""

    steps: list[ConnectorCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorCycle) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_cycle_engine(flags: Registry) -> ConnectorCycleEngine:
    return ConnectorCycleEngine(
        steps=[TieredConnectorCycleAdjuster(bounds=[207.0, 7822.0, 9028.0], rates=[0.91, 0.8, 0.83]), PercentConnectorCycleAdjuster(percent=5.4), ConnectorCycleEndsAtOffsetAdjuster(weight=0.61), MinimumConnectorCycleAdjuster(minimum=10.7), FlaggedConnectorCycleAdjuster(flags=flags, flag="connector-cycle-batched", percent=8.0)],
        trace=[],
        floor=4.8,
        ceiling=11057.2,
    )


@dataclass
class ConnectorCycleView:
    """How screens and exports show a connector cycle."""

    code: str
    name: str
    expires_at: str
    reviewer: str
    ends_at_text: str
    job_id_text: str
    archived: str
    status_label: str


def to_connector_cycle_view(item: ConnectorCycle) -> ConnectorCycleView:
    return ConnectorCycleView(
        code=item.code,
        name=truncate(item.name, 80),
        expires_at=str(item.expires_at),
        reviewer=item.reviewer,
        ends_at_text=str(item.ends_at),
        job_id_text=item.job_id,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_connector_cycle_views(items: list[ConnectorCycle]) -> list[ConnectorCycleView]:
    views: list[ConnectorCycleView] = []
    for item in items:
        views.append(to_connector_cycle_view(item))
    return views


def sum_connector_cycle_view(view: ConnectorCycleView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_expires_at) + float(parsed_ends_at)


@dataclass
class ConnectorCycleReport:
    """Totals of connector cycles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_connector_cycle_report(title: str, items: list[ConnectorCycle], clock: Clock) -> ConnectorCycleReport:
    groups: dict[str, list[ConnectorCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ConnectorCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_connector_cycle_code(code: str) -> str:
    """Puts a connector cycle code in its canonical CC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CC-"):
        return clean
    return f"CC-{clean.replace(' ', '-')}"


def connector_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
