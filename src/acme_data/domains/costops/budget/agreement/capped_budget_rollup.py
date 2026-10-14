"""Capped budget rollups: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedBudgetRollupStatus(StrEnum):
    """Where a capped budget rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedBudgetRollup:
    """One capped budget rollup, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    segment: str
    feature_name: str
    status: CappedBudgetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBudgetRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedBudgetRollupStatus) -> bool:
        match self.status:
            case CappedBudgetRollupStatus.REQUESTED:
                match next_:
                    case CappedBudgetRollupStatus.GRANTED | CappedBudgetRollupStatus.REVOKED:
                        return True
                return False
            case CappedBudgetRollupStatus.GRANTED:
                match next_:
                    case CappedBudgetRollupStatus.REVOKED:
                        return True
                return False
            case CappedBudgetRollupStatus.REVOKED:
                return next_ == CappedBudgetRollupStatus.EXPIRED
        return False

    def move_to(self, next_: CappedBudgetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped budget rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> CappedBudgetRollup:
        return CappedBudgetRollup(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            segment=self.segment,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_budget_rollup(code: str, name: str) -> CappedBudgetRollup:
    """Starts a capped budget rollup in status requested."""
    return CappedBudgetRollup(
        code=code,
        name=name,
        sequence=0,
        segment="",
        feature_name="",
        status=CappedBudgetRollupStatus.REQUESTED,
    )


class CappedBudgetRollupRule(Protocol):
    """A rule a capped budget rollup must pass. Check returns its problems, or none."""

    def check(self, item: CappedBudgetRollup) -> list[str]: ...


@dataclass
class CappedBudgetRollupCodeLengthRule:
    max_length: int

    def check(self, item: CappedBudgetRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBudgetRollupAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: CappedBudgetRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is not allowed"]
        return []


@dataclass
class CappedBudgetRollupFeatureNameLengthRule:
    max_length: int

    def check(self, item: CappedBudgetRollup) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBudgetRollupValidator:
    """Runs every rule of a capped budget rollup."""

    rules: list[CappedBudgetRollupRule]

    def validate(self, item: CappedBudgetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedBudgetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedBudgetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_budget_rollup_validator() -> CappedBudgetRollupValidator:
    return CappedBudgetRollupValidator(
        rules=[CappedBudgetRollupCodeLengthRule(max_length=16), CappedBudgetRollupAllowedFeatureNameRule(allowed=["rolling", "manual", "lenient"]), CappedBudgetRollupFeatureNameLengthRule(max_length=120)],
    )


@dataclass
class CappedBudgetRollupReport:
    """Totals of capped budget rollups by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_capped_budget_rollup_report(
    title: str,
    items: list[CappedBudgetRollup],
    clock: Clock,
) -> CappedBudgetRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedBudgetRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_budget_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82322.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82322.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_budget_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-budget-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
