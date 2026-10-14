"""Deployment ledgers: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentLedgerStatus(StrEnum):
    """Where a deployment ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentLedger:
    """The record of a deployment ledger and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    ends_at: int
    null_ratio: float
    external_ref: str
    reviewer: str
    currency: str
    status: DeploymentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentLedgerStatus) -> bool:
        match self.status:
            case DeploymentLedgerStatus.NEW:
                match next_:
                    case DeploymentLedgerStatus.DONE | DeploymentLedgerStatus.FAILED:
                        return True
                return False
            case DeploymentLedgerStatus.QUEUED:
                match next_:
                    case DeploymentLedgerStatus.RUNNING | DeploymentLedgerStatus.FAILED:
                        return True
                return False
            case DeploymentLedgerStatus.RUNNING:
                match next_:
                    case DeploymentLedgerStatus.DONE | DeploymentLedgerStatus.FAILED:
                        return True
                return False
            case DeploymentLedgerStatus.DONE:
                match next_:
                    case DeploymentLedgerStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.ends_at) + self.null_ratio, 2)

    def copy(self) -> DeploymentLedger:
        return DeploymentLedger(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            ends_at=self.ends_at,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_ledger(code: str, name: str) -> DeploymentLedger:
    """Starts a deployment ledger in status new."""
    return DeploymentLedger(
        code=code,
        name=name,
        attributes={},
        ends_at=0,
        null_ratio=0.0,
        external_ref="",
        reviewer="",
        currency="",
        status=DeploymentLedgerStatus.NEW,
    )


class DeploymentLedgerRule(Protocol):
    """A rule a deployment ledger must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentLedger) -> list[str]: ...


@dataclass
class DeploymentLedgerReviewerLengthRule:
    max_length: int

    def check(self, item: DeploymentLedger) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentLedgerRequiredExternalRefRule:
    message: str

    def check(self, item: DeploymentLedger) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentLedgerRequiredNameRule:
    message: str

    def check(self, item: DeploymentLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentLedgerNameLengthRule:
    max_length: int

    def check(self, item: DeploymentLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentLedgerNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentLedger) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class DeploymentLedgerValidator:
    """Runs every rule of a deployment ledger."""

    rules: list[DeploymentLedgerRule]

    def validate(self, item: DeploymentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_ledger_validator() -> DeploymentLedgerValidator:
    return DeploymentLedgerValidator(
        rules=[DeploymentLedgerReviewerLengthRule(max_length=16), DeploymentLedgerRequiredExternalRefRule(message="deployment ledger needs an entry"), DeploymentLedgerRequiredNameRule(message="deployment ledger needs an entry"), DeploymentLedgerNameLengthRule(max_length=3600), DeploymentLedgerNullRatioRangeRule(min=7.2, max=2297.3)],
    )


class DeploymentLedgerModifier(Protocol):
    """One step of the deployment ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentLedger, value: float) -> float: ...


@dataclass
class PercentDeploymentLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentLedgerEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: DeploymentLedger, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapDeploymentLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameDeploymentLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDeploymentLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentLedgerEngine:
    """Runs the deployment ledger steps in order and keeps a trace of each."""

    steps: list[DeploymentLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeploymentLedger) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_deployment_ledger_engine() -> DeploymentLedgerEngine:
    return DeploymentLedgerEngine(
        steps=[PercentDeploymentLedgerAdjuster(percent=-1.0), DeploymentLedgerEndsAtOffsetAdjuster(weight=0.71), CapDeploymentLedgerAdjuster(cap=48496.0), NameDeploymentLedgerAdjuster(factors={"online": 1.1, "east": 0.82, "central": 1.03}), RoundingDeploymentLedgerAdjuster(step=1.0)],
        trace=[],
        floor=0.2,
        ceiling=78273.3,
    )


@dataclass
class DeploymentLedgerReport:
    """Totals of deployment ledgers by name."""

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


def build_deployment_ledger_report(
    title: str,
    items: list[DeploymentLedger],
    clock: Clock,
) -> DeploymentLedgerReport:
    groups: dict[str, list[DeploymentLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return DeploymentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def deployment_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_deployment_ledger_code(code: str) -> str:
    """Puts a deployment ledger code in its canonical DL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DL-"):
        return clean
    return f"DL-{clean.replace(' ', '-')}"
