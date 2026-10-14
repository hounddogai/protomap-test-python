"""Rolling exposure cycles: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.estimate.pending_analysis_estimate import (
    PendingAnalysisEstimate,
    classify_pending_analysis_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingExposureCycleStatus(StrEnum):
    """Where a rolling exposure cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingExposureCycle:
    """A rolling exposure cycle as the exposure team keeps it."""

    code: str
    title: str
    active: bool
    currency: str
    archived: bool
    quantity: int
    status: RollingExposureCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExposureCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingExposureCycleStatus) -> bool:
        match self.status:
            case RollingExposureCycleStatus.IDLE:
                match next_:
                    case RollingExposureCycleStatus.STOPPED:
                        return True
                return False
            case RollingExposureCycleStatus.WARMING:
                match next_:
                    case RollingExposureCycleStatus.STOPPED:
                        return True
                return False
            case RollingExposureCycleStatus.READY:
                return next_ == RollingExposureCycleStatus.DRAINING
            case RollingExposureCycleStatus.DRAINING:
                match next_:
                    case RollingExposureCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingExposureCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling exposure cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RollingExposureCycle:
        return RollingExposureCycle(
            code=self.code,
            title=self.title,
            active=self.active,
            currency=self.currency,
            archived=self.archived,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_exposure_cycle(code: str, title: str) -> RollingExposureCycle:
    """Starts a rolling exposure cycle in status idle."""
    return RollingExposureCycle(
        code=code,
        title=title,
        active=False,
        currency="",
        archived=False,
        quantity=0,
        status=RollingExposureCycleStatus.IDLE,
    )


class RollingExposureCycleRule(Protocol):
    """A rule a rolling exposure cycle must pass. Check returns its problems, or none."""

    def check(self, item: RollingExposureCycle) -> list[str]: ...


@dataclass
class RollingExposureCycleActiveGuardRule:
    limit: int

    def check(self, item: RollingExposureCycle) -> list[str]:
        if item.active and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while active"]
        return []


@dataclass
class RollingExposureCycleRequiredCurrencyRule:
    message: str

    def check(self, item: RollingExposureCycle) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureCycleCodeLengthRule:
    max_length: int

    def check(self, item: RollingExposureCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExposureCycleRequiredTitleRule:
    message: str

    def check(self, item: RollingExposureCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureCycleValidator:
    """Runs every rule of a rolling exposure cycle."""

    rules: list[RollingExposureCycleRule]

    def validate(self, item: RollingExposureCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingExposureCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExposureCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_exposure_cycle_validator() -> RollingExposureCycleValidator:
    return RollingExposureCycleValidator(
        rules=[RollingExposureCycleActiveGuardRule(limit=64), RollingExposureCycleRequiredCurrencyRule(message="rolling exposure cycle needs this field"), RollingExposureCycleCodeLengthRule(max_length=64), RollingExposureCycleRequiredTitleRule(message="rolling exposure cycle needs a value")],
    )


@dataclass
class RollingExposureCycleReport:
    """Totals of rolling exposure cycles by title."""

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


def build_rolling_exposure_cycle_report(
    title: str,
    items: list[RollingExposureCycle],
    clock: Clock,
) -> RollingExposureCycleReport:
    groups: dict[str, list[RollingExposureCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingExposureCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingExposureCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_exposure_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rolling_exposure_cycle_code(code: str) -> str:
    """Puts a rolling exposure cycle code in its canonical REC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REC-"):
        return clean
    return f"REC-{clean.replace(' ', '-')}"


def probe_rolling_exposure_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-exposure-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rolling_exposure_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_analysis_estimates_for_cycle(items: list[PendingAnalysisEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_exposure_cycles_from_estimate(
    items: list[PendingAnalysisEstimate],
) -> list[RollingExposureCycle]:
    out: list[RollingExposureCycle] = []
    for item in items:
        derived = new_rolling_exposure_cycle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_rolling_exposure_cycle(item: RollingExposureCycle) -> str:
    return classify_pending_analysis_estimate(item.measured_value())
