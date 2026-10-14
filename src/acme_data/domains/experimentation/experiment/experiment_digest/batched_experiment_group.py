"""Batched experiment groups: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedExperimentGroupStatus(StrEnum):
    """Where a batched experiment group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedExperimentGroup:
    """One batched experiment group, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    amount: float
    owner_team: str
    row_count: int
    notes: str
    null_ratio: float
    currency: str
    country: str
    batch_size: int
    status: BatchedExperimentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExperimentGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedExperimentGroupStatus) -> bool:
        match self.status:
            case BatchedExperimentGroupStatus.IDLE:
                return next_ == BatchedExperimentGroupStatus.WARMING or next_ == BatchedExperimentGroupStatus.READY
            case BatchedExperimentGroupStatus.WARMING:
                match next_:
                    case BatchedExperimentGroupStatus.STOPPED:
                        return True
                return False
            case BatchedExperimentGroupStatus.READY:
                match next_:
                    case BatchedExperimentGroupStatus.STOPPED:
                        return True
                return False
            case BatchedExperimentGroupStatus.DRAINING:
                return next_ == BatchedExperimentGroupStatus.STOPPED
        return False

    def move_to(self, next_: BatchedExperimentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched experiment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched experiment group'} {self.code}"

    def projected_load(self) -> float:
        return round(self.amount * self.null_ratio, 2)

    def copy(self) -> BatchedExperimentGroup:
        return BatchedExperimentGroup(
            code=self.code,
            name=self.name,
            discount=self.discount,
            amount=self.amount,
            owner_team=self.owner_team,
            row_count=self.row_count,
            notes=self.notes,
            null_ratio=self.null_ratio,
            currency=self.currency,
            country=self.country,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_experiment_group(code: str, name: str) -> BatchedExperimentGroup:
    """Starts a batched experiment group in status idle."""
    return BatchedExperimentGroup(
        code=code,
        name=name,
        discount=0.0,
        amount=0.0,
        owner_team="",
        row_count=0,
        notes="",
        null_ratio=0.0,
        currency="",
        country="",
        batch_size=0,
        status=BatchedExperimentGroupStatus.IDLE,
    )


class BatchedExperimentGroupRule(Protocol):
    """A rule a batched experiment group must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExperimentGroup) -> list[str]: ...


@dataclass
class BatchedExperimentGroupCodePrefixRule:
    prefix: str

    def check(self, item: BatchedExperimentGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedExperimentGroupRequiredCodeRule:
    message: str

    def check(self, item: BatchedExperimentGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExperimentGroupRequiredNameRule:
    message: str

    def check(self, item: BatchedExperimentGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExperimentGroupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedExperimentGroup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExperimentGroupValidator:
    """Runs every rule of a batched experiment group."""

    rules: list[BatchedExperimentGroupRule]

    def validate(self, item: BatchedExperimentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedExperimentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExperimentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_experiment_group_validator() -> BatchedExperimentGroupValidator:
    return BatchedExperimentGroupValidator(
        rules=[BatchedExperimentGroupCodePrefixRule(prefix="Q"), BatchedExperimentGroupRequiredCodeRule(message="batched experiment group needs this field"), BatchedExperimentGroupRequiredNameRule(message="batched experiment group needs a value"), BatchedExperimentGroupOwnerTeamLengthRule(max_length=1000)],
    )


class BatchedExperimentGroupFactor(Protocol):
    """One step of the batched experiment group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExperimentGroup, value: float) -> float: ...


@dataclass
class TieredBatchedExperimentGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExperimentGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamBatchedExperimentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedExperimentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedExperimentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExperimentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedExperimentGroupEngine:
    """Runs the batched experiment group steps in order and keeps a trace of each."""

    steps: list[BatchedExperimentGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedExperimentGroup) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExperimentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_experiment_group_engine() -> BatchedExperimentGroupEngine:
    return BatchedExperimentGroupEngine(
        steps=[TieredBatchedExperimentGroupAdjuster(bounds=[1818.0, 2203.0, 6233.0, 9959.0], rates=[1.15, 0.94, 0.91, 1.19]), OwnerTeamBatchedExperimentGroupAdjuster(factors={"south": 1.05}), CapBatchedExperimentGroupAdjuster(cap=8007.0)],
        trace=[],
        floor=1.5,
        ceiling=91406.1,
    )


@dataclass
class BatchedExperimentGroupReport:
    """Totals of batched experiment groups by owner team."""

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


def build_batched_experiment_group_report(
    title: str,
    items: list[BatchedExperimentGroup],
    clock: Clock,
) -> BatchedExperimentGroupReport:
    groups: dict[str, list[BatchedExperimentGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedExperimentGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return BatchedExperimentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_experiment_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def batched_experiment_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_experiment_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-experiment-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_experiment_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50729.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50729.0:
            break
        spent += amount
        accepted += 1
    return accepted
