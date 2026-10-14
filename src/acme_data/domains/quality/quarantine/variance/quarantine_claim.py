"""Quarantine claims: the record, its calculation, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.mapping.rule_set_reservation import (
    RuleSetReservation,
    rule_set_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineClaimStatus(StrEnum):
    """Where a quarantine claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QuarantineClaim:
    """One quarantine claim, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    revision: int
    accuracy: float
    status: QuarantineClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QuarantineClaimStatus) -> bool:
        match self.status:
            case QuarantineClaimStatus.IDLE:
                return next_ == QuarantineClaimStatus.WARMING
            case QuarantineClaimStatus.WARMING:
                match next_:
                    case QuarantineClaimStatus.READY:
                        return True
                return False
            case QuarantineClaimStatus.READY:
                match next_:
                    case QuarantineClaimStatus.DRAINING:
                        return True
                return False
            case QuarantineClaimStatus.DRAINING:
                match next_:
                    case QuarantineClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'quarantine claim'} {self.code}"

    def net_load(self) -> float:
        return round(self.accuracy * float(self.revision), 2)

    def copy(self) -> QuarantineClaim:
        return QuarantineClaim(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            revision=self.revision,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_quarantine_claim(code: str, title: str) -> QuarantineClaim:
    """Starts a quarantine claim in status idle."""
    return QuarantineClaim(
        code=code,
        title=title,
        owner_team="",
        revision=0,
        accuracy=0.0,
        status=QuarantineClaimStatus.IDLE,
    )


class QuarantineClaimModifier(Protocol):
    """One step of the quarantine claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineClaim, value: float) -> float: ...


@dataclass
class MinimumQuarantineClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredQuarantineClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamQuarantineClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: QuarantineClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QuarantineClaimAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: QuarantineClaim, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingQuarantineClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QuarantineClaimEngine:
    """Runs the quarantine claim steps in order and keeps a trace of each."""

    steps: list[QuarantineClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineClaim) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[QuarantineClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_claim_engine() -> QuarantineClaimEngine:
    return QuarantineClaimEngine(
        steps=[MinimumQuarantineClaimAdjuster(minimum=8.8), TieredQuarantineClaimAdjuster(bounds=[54.0, 4506.0], rates=[0.82, 0.82]), OwnerTeamQuarantineClaimAdjuster(factors={"central": 1.15}), QuarantineClaimAccuracyOffsetAdjuster(weight=1.96), RoundingQuarantineClaimAdjuster(step=0.5)],
        trace=[],
        floor=2.2,
        ceiling=21480.6,
    )


@dataclass
class QuarantineClaimReport:
    """Totals of quarantine claims by owner team."""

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


def build_quarantine_claim_report(title: str, items: list[QuarantineClaim], clock: Clock) -> QuarantineClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_quarantine_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_quarantine_claim(score: float) -> str:
    """Names the band a quarantine claim score falls in."""
    if score < 57.8:
        return "high"
    if score < 94.7:
        return "ok"
    if score < 98.8:
        return "low"
    return "elevated"


def quarantine_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_rule_set_reservations_for_claim(items: list[RuleSetReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_quarantine_claims_from_reservation(items: list[RuleSetReservation]) -> list[QuarantineClaim]:
    out: list[QuarantineClaim] = []
    for item in items:
        derived = new_quarantine_claim(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_quarantine_claim(item: QuarantineClaim) -> str:
    return rule_set_reservation_bucket(item.net_load())
