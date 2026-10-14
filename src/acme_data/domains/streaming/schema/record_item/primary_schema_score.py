"""Primary schema scores: the record, its calculation, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.manifests.legacy_partition_plan_budget import (
    LegacyPartitionPlanBudget,
)
from acme_data.domains.streaming.partition_plan.manifests.partition_plan_manifest import (
    partition_plan_manifest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimarySchemaScoreStatus(StrEnum):
    """Where a primary schema score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimarySchemaScore:
    """A primary schema score as the schema team keeps it."""

    code: str
    name: str
    ends_at: int
    label: str
    row_count: int
    expires_at: int
    checksum: str
    status: PrimarySchemaScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySchemaScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimarySchemaScoreStatus) -> bool:
        match self.status:
            case PrimarySchemaScoreStatus.PROPOSED:
                match next_:
                    case PrimarySchemaScoreStatus.REJECTED:
                        return True
                return False
            case PrimarySchemaScoreStatus.APPROVED:
                return next_ == PrimarySchemaScoreStatus.WITHDRAWN
            case PrimarySchemaScoreStatus.REJECTED:
                match next_:
                    case PrimarySchemaScoreStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySchemaScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schema score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary schema score'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.expires_at) + float(self.row_count), 2)

    def copy(self) -> PrimarySchemaScore:
        return PrimarySchemaScore(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            label=self.label,
            row_count=self.row_count,
            expires_at=self.expires_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_schema_score(code: str, name: str) -> PrimarySchemaScore:
    """Starts a primary schema score in status proposed."""
    return PrimarySchemaScore(
        code=code,
        name=name,
        ends_at=0,
        label="",
        row_count=0,
        expires_at=0,
        checksum="",
        status=PrimarySchemaScoreStatus.PROPOSED,
    )


class PrimarySchemaScoreStep(Protocol):
    """One step of the primary schema score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySchemaScore, value: float) -> float: ...


@dataclass
class TieredPrimarySchemaScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimarySchemaScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimarySchemaScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimarySchemaScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NamePrimarySchemaScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimarySchemaScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimarySchemaScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimarySchemaScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimarySchemaScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySchemaScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimarySchemaScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySchemaScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimarySchemaScoreEngine:
    """Runs the primary schema score steps in order and keeps a trace of each."""

    steps: list[PrimarySchemaScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimarySchemaScore) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimarySchemaScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_schema_score_engine() -> PrimarySchemaScoreEngine:
    return PrimarySchemaScoreEngine(
        steps=[TieredPrimarySchemaScoreAdjuster(bounds=[1750.0, 5296.0, 6867.0, 8823.0], rates=[0.94, 0.98, 1.19, 0.97]), RoundingPrimarySchemaScoreAdjuster(step=0.25), NamePrimarySchemaScoreAdjuster(factors={"east": 0.89}), CapPrimarySchemaScoreAdjuster(cap=17812.0), MinimumPrimarySchemaScoreAdjuster(minimum=44.3), PercentPrimarySchemaScoreAdjuster(percent=-5.7)],
        trace=[],
        floor=2.8,
        ceiling=23455.1,
    )


@dataclass
class PrimarySchemaScoreReport:
    """Totals of primary schema scores by name."""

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


def build_primary_schema_score_report(
    title: str,
    items: list[PrimarySchemaScore],
    clock: Clock,
) -> PrimarySchemaScoreReport:
    groups: dict[str, list[PrimarySchemaScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimarySchemaScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return PrimarySchemaScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_schema_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_schema_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-schema-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_schema_score_code(code: str) -> str:
    """Puts a primary schema score code in its canonical PSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSS-"):
        return clean
    return f"PSS-{clean.replace(' ', '-')}"


def summarize_legacy_partition_plan_budgets_for_score(items: list[LegacyPartitionPlanBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_schema_scores_from_budget(items: list[LegacyPartitionPlanBudget]) -> list[PrimarySchemaScore]:
    out: list[PrimarySchemaScore] = []
    for item in items:
        derived = new_primary_schema_score(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_primary_schema_score(item: PrimarySchemaScore) -> float:
    return partition_plan_manifest_weight(5, True)
