"""Regional idle cluster reservations: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalIdleClusterReservationStatus(StrEnum):
    """Where a regional idle cluster reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalIdleClusterReservation:
    """The record of a regional idle cluster reservation and its current status."""

    code: str
    title: str
    active: bool
    model_id: str
    margin: float
    retries: int
    status: RegionalIdleClusterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterReservationStatus) -> bool:
        match self.status:
            case RegionalIdleClusterReservationStatus.REQUESTED:
                return next_ == RegionalIdleClusterReservationStatus.REVOKED or next_ == RegionalIdleClusterReservationStatus.EXPIRED
            case RegionalIdleClusterReservationStatus.GRANTED:
                return next_ == RegionalIdleClusterReservationStatus.REVOKED or next_ == RegionalIdleClusterReservationStatus.EXPIRED
            case RegionalIdleClusterReservationStatus.REVOKED:
                match next_:
                    case RegionalIdleClusterReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalIdleClusterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional idle cluster reservation'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.retries) - self.margin, 2)

    def copy(self) -> RegionalIdleClusterReservation:
        return RegionalIdleClusterReservation(
            code=self.code,
            title=self.title,
            active=self.active,
            model_id=self.model_id,
            margin=self.margin,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_idle_cluster_reservation(code: str, title: str) -> RegionalIdleClusterReservation:
    """Starts a regional idle cluster reservation in status requested."""
    return RegionalIdleClusterReservation(
        code=code,
        title=title,
        active=False,
        model_id="",
        margin=0.0,
        retries=0,
        status=RegionalIdleClusterReservationStatus.REQUESTED,
    )


class RegionalIdleClusterReservationRule(Protocol):
    """A rule a regional idle cluster reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIdleClusterReservation) -> list[str]: ...


@dataclass
class RegionalIdleClusterReservationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalIdleClusterReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalIdleClusterReservationCodeLengthRule:
    max_length: int

    def check(self, item: RegionalIdleClusterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIdleClusterReservationRequiredTitleRule:
    message: str

    def check(self, item: RegionalIdleClusterReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterReservationValidator:
    """Runs every rule of a regional idle cluster reservation."""

    rules: list[RegionalIdleClusterReservationRule]

    def validate(self, item: RegionalIdleClusterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalIdleClusterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIdleClusterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_idle_cluster_reservation_validator() -> RegionalIdleClusterReservationValidator:
    return RegionalIdleClusterReservationValidator(
        rules=[RegionalIdleClusterReservationCodePrefixRule(prefix="ACM"), RegionalIdleClusterReservationCodeLengthRule(max_length=255), RegionalIdleClusterReservationRequiredTitleRule(message="regional idle cluster reservation needs an entry")],
    )


class RegionalIdleClusterReservationStep(Protocol):
    """One step of the regional idle cluster reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalIdleClusterReservation, value: float) -> float: ...


@dataclass
class CapRegionalIdleClusterReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalIdleClusterReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalIdleClusterReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalIdleClusterReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalIdleClusterReservationMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: RegionalIdleClusterReservation, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class MinimumRegionalIdleClusterReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalIdleClusterReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalIdleClusterReservationEngine:
    """Runs the regional idle cluster reservation steps in order and keeps a trace of each."""

    steps: list[RegionalIdleClusterReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalIdleClusterReservation) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalIdleClusterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_idle_cluster_reservation_engine(flags: Registry) -> RegionalIdleClusterReservationEngine:
    return RegionalIdleClusterReservationEngine(
        steps=[CapRegionalIdleClusterReservationAdjuster(cap=18242.0), FlaggedRegionalIdleClusterReservationAdjuster(flags=flags, flag="regional-idle-cluster-reservation-scheduled", percent=-0.1), RegionalIdleClusterReservationMarginOffsetAdjuster(weight=1.22), MinimumRegionalIdleClusterReservationAdjuster(minimum=36.4)],
        trace=[],
        floor=1.5,
        ceiling=4425.6,
    )


@dataclass
class RegionalIdleClusterReservationReport:
    """Totals of regional idle cluster reservations by title."""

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


def build_regional_idle_cluster_reservation_report(
    title: str,
    items: list[RegionalIdleClusterReservation],
    clock: Clock,
) -> RegionalIdleClusterReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalIdleClusterReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_idle_cluster_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def regional_idle_cluster_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81969.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81969.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_idle_cluster_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_idle_cluster_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
