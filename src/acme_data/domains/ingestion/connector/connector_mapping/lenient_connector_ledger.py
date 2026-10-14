"""Lenient connector ledgers: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class LenientConnectorLedgerStatus(StrEnum):
    """Where a lenient connector ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientConnectorLedger:
    """The record of a lenient connector ledger and its current status."""

    code: str
    name: str
    bytes_scanned: int
    owner_team: str
    ends_at: int
    drift: float
    status: LenientConnectorLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConnectorLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientConnectorLedgerStatus) -> bool:
        match self.status:
            case LenientConnectorLedgerStatus.PLANNED:
                return next_ == LenientConnectorLedgerStatus.SCHEDULED or next_ == LenientConnectorLedgerStatus.IN_PROGRESS
            case LenientConnectorLedgerStatus.SCHEDULED:
                return next_ == LenientConnectorLedgerStatus.COMPLETED
            case LenientConnectorLedgerStatus.IN_PROGRESS:
                return next_ == LenientConnectorLedgerStatus.COMPLETED
            case LenientConnectorLedgerStatus.COMPLETED:
                return next_ == LenientConnectorLedgerStatus.CANCELLED
        return False

    def move_to(self, next_: LenientConnectorLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient connector ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient connector ledger'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.ends_at) - self.drift, 2)

    def copy(self) -> LenientConnectorLedger:
        return LenientConnectorLedger(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_connector_ledger(code: str, name: str) -> LenientConnectorLedger:
    """Starts a lenient connector ledger in status planned."""
    return LenientConnectorLedger(
        code=code,
        name=name,
        bytes_scanned=0,
        owner_team="",
        ends_at=0,
        drift=0.0,
        status=LenientConnectorLedgerStatus.PLANNED,
    )


class LenientConnectorLedgerRule(Protocol):
    """A rule a lenient connector ledger must pass. Check returns its problems, or none."""

    def check(self, item: LenientConnectorLedger) -> list[str]: ...


@dataclass
class LenientConnectorLedgerEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientConnectorLedger) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class LenientConnectorLedgerRequiredCodeRule:
    message: str

    def check(self, item: LenientConnectorLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorLedgerDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientConnectorLedger) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientConnectorLedgerNameLengthRule:
    max_length: int

    def check(self, item: LenientConnectorLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConnectorLedgerValidator:
    """Runs every rule of a lenient connector ledger."""

    rules: list[LenientConnectorLedgerRule]

    def validate(self, item: LenientConnectorLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientConnectorLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConnectorLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_connector_ledger_validator() -> LenientConnectorLedgerValidator:
    return LenientConnectorLedgerValidator(
        rules=[LenientConnectorLedgerEndsAtRangeRule(min=80, max=1000), LenientConnectorLedgerRequiredCodeRule(message="lenient connector ledger needs an entry"), LenientConnectorLedgerDriftRangeRule(min=7.8, max=1830.5), LenientConnectorLedgerNameLengthRule(max_length=64)],
    )


class LenientConnectorLedgerStep(Protocol):
    """One step of the lenient connector ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConnectorLedger, value: float) -> float: ...


@dataclass
class FlaggedLenientConnectorLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientConnectorLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamLenientConnectorLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LenientConnectorLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientConnectorLedgerEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LenientConnectorLedger, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentLenientConnectorLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientConnectorLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientConnectorLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientConnectorLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientConnectorLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientConnectorLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientConnectorLedgerEngine:
    """Runs the lenient connector ledger steps in order and keeps a trace of each."""

    steps: list[LenientConnectorLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientConnectorLedger) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientConnectorLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_connector_ledger_engine(flags: Registry) -> LenientConnectorLedgerEngine:
    return LenientConnectorLedgerEngine(
        steps=[FlaggedLenientConnectorLedgerAdjuster(flags=flags, flag="lenient-connector-ledger-default", percent=-1.3), OwnerTeamLenientConnectorLedgerAdjuster(factors={"north": 0.86, "online": 1.2, "retail": 1.12}), LenientConnectorLedgerEndsAtOffsetAdjuster(weight=0.16), PercentLenientConnectorLedgerAdjuster(percent=-19.8), MinimumLenientConnectorLedgerAdjuster(minimum=38.5), CapLenientConnectorLedgerAdjuster(cap=48437.0)],
        trace=[],
        floor=2.8,
        ceiling=2728.3,
    )


@dataclass
class LenientConnectorLedgerView:
    """How screens and exports show a lenient connector ledger."""

    code_text: str
    name_text: str
    bytes_scanned: str
    owner_team_text: str
    ends_at_text: str
    drift_text: str
    status_label: str


def to_lenient_connector_ledger_view(item: LenientConnectorLedger) -> LenientConnectorLedgerView:
    return LenientConnectorLedgerView(
        code_text=item.code,
        name_text=item.name,
        bytes_scanned=str(item.bytes_scanned),
        owner_team_text=truncate(item.owner_team, 64),
        ends_at_text=str(item.ends_at),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_connector_ledger_views(items: list[LenientConnectorLedger]) -> list[LenientConnectorLedgerView]:
    views: list[LenientConnectorLedgerView] = []
    for item in items:
        views.append(to_lenient_connector_ledger_view(item))
    return views


def sum_lenient_connector_ledger_view(view: LenientConnectorLedgerView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ends_at = int(view.ends_at_text)
    parsed_drift = float(view.drift_text)
    return float(parsed_bytes_scanned) + float(parsed_ends_at) + parsed_drift


def lenient_connector_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16200.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16200.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_connector_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
