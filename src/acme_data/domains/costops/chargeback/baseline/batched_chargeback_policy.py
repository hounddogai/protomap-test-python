"""Batched chargeback policies: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.checkpoint.chargeback_checkpoint import (
    ChargebackCheckpoint,
    chargeback_checkpoint_bucket,
)
from acme_data.domains.costops.idle_cluster.batch.idle_cluster_batch import IdleClusterBatch
from acme_data.domains.costops.idle_cluster.batch.primary_idle_cluster_reservation import (
    normalize_primary_idle_cluster_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedChargebackPolicyStatus(StrEnum):
    """Where a batched chargeback policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedChargebackPolicy:
    """One batched chargeback policy, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    ratio: float
    batch_size: int
    score: float
    attributes: dict[str, str]
    accuracy: float
    capacity: int
    status: BatchedChargebackPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedChargebackPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedChargebackPolicyStatus) -> bool:
        match self.status:
            case BatchedChargebackPolicyStatus.REQUESTED:
                return next_ == BatchedChargebackPolicyStatus.GRANTED or next_ == BatchedChargebackPolicyStatus.EXPIRED
            case BatchedChargebackPolicyStatus.GRANTED:
                match next_:
                    case BatchedChargebackPolicyStatus.REVOKED:
                        return True
                return False
            case BatchedChargebackPolicyStatus.REVOKED:
                return next_ == BatchedChargebackPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedChargebackPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched chargeback policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.accuracy + self.score, 2)

    def copy(self) -> BatchedChargebackPolicy:
        return BatchedChargebackPolicy(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            batch_size=self.batch_size,
            score=self.score,
            attributes=self.attributes,
            accuracy=self.accuracy,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_chargeback_policy(code: str, name: str) -> BatchedChargebackPolicy:
    """Starts a batched chargeback policy in status requested."""
    return BatchedChargebackPolicy(
        code=code,
        name=name,
        freshness_hours=0,
        ratio=0.0,
        batch_size=0,
        score=0.0,
        attributes={},
        accuracy=0.0,
        capacity=0,
        status=BatchedChargebackPolicyStatus.REQUESTED,
    )


class BatchedChargebackPolicyRule(Protocol):
    """A rule a batched chargeback policy must pass. Check returns its problems, or none."""

    def check(self, item: BatchedChargebackPolicy) -> list[str]: ...


@dataclass
class BatchedChargebackPolicyCodeLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackPolicyBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BatchedChargebackPolicy) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BatchedChargebackPolicyRequiredCodeRule:
    message: str

    def check(self, item: BatchedChargebackPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedChargebackPolicyRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedChargebackPolicy) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedChargebackPolicyValidator:
    """Runs every rule of a batched chargeback policy."""

    rules: list[BatchedChargebackPolicyRule]

    def validate(self, item: BatchedChargebackPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedChargebackPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedChargebackPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_chargeback_policy_validator() -> BatchedChargebackPolicyValidator:
    return BatchedChargebackPolicyValidator(
        rules=[BatchedChargebackPolicyCodeLengthRule(max_length=64), BatchedChargebackPolicyBatchSizeRangeRule(min=16, max=80), BatchedChargebackPolicyRequiredCodeRule(message="batched chargeback policy needs this field"), BatchedChargebackPolicyRatioRangeRule(min=7.5, max=1386.5)],
    )


class BatchedChargebackPolicyStep(Protocol):
    """One step of the batched chargeback policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedChargebackPolicy, value: float) -> float: ...


@dataclass
class RoundingBatchedChargebackPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedChargebackPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedChargebackPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedChargebackPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedChargebackPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedChargebackPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedChargebackPolicyFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: BatchedChargebackPolicy, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class NameBatchedChargebackPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedChargebackPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedChargebackPolicyEngine:
    """Runs the batched chargeback policy steps in order and keeps a trace of each."""

    steps: list[BatchedChargebackPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedChargebackPolicy) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[BatchedChargebackPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_chargeback_policy_engine(flags: Registry) -> BatchedChargebackPolicyEngine:
    return BatchedChargebackPolicyEngine(
        steps=[RoundingBatchedChargebackPolicyAdjuster(step=5.0), CapBatchedChargebackPolicyAdjuster(cap=30953.0), FlaggedBatchedChargebackPolicyAdjuster(flags=flags, flag="batched-chargeback-policy-strict", percent=-0.8), BatchedChargebackPolicyFreshnessHoursOffsetAdjuster(weight=0.56), NameBatchedChargebackPolicyAdjuster(factors={"online": 0.74, "west": 0.89, "east": 1.24})],
        trace=[],
        floor=4.7,
        ceiling=68114.4,
    )


@dataclass
class BatchedChargebackPolicyReport:
    """Totals of batched chargeback policies by name."""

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


def build_batched_chargeback_policy_report(
    title: str,
    items: list[BatchedChargebackPolicy],
    clock: Clock,
) -> BatchedChargebackPolicyReport:
    groups: dict[str, list[BatchedChargebackPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedChargebackPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return BatchedChargebackPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_chargeback_policy(score: float) -> str:
    """Names the band a batched chargeback policy score falls in."""
    if score < 1.4:
        return "critical"
    if score < 44.5:
        return "elevated"
    if score < 60.3:
        return "minimal"
    if score < 93.1:
        return "watch"
    return "low"


def batched_chargeback_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31020.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31020.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_idle_cluster_batches_for_policy(items: list[IdleClusterBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_chargeback_policies_from_batch(items: list[IdleClusterBatch]) -> list[BatchedChargebackPolicy]:
    out: list[BatchedChargebackPolicy] = []
    for item in items:
        derived = new_batched_chargeback_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_batched_chargeback_policy(item: BatchedChargebackPolicy) -> str:
    return normalize_primary_idle_cluster_reservation_code(item.code)


def summarize_chargeback_checkpoints_for_policy(items: list[ChargebackCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_batched_chargeback_policies_from_checkpoint(
    items: list[ChargebackCheckpoint],
) -> list[BatchedChargebackPolicy]:
    out: list[BatchedChargebackPolicy] = []
    for item in items:
        derived = new_batched_chargeback_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_batched_chargeback_policy(item: BatchedChargebackPolicy) -> str:
    return chargeback_checkpoint_bucket(item.net_value())
