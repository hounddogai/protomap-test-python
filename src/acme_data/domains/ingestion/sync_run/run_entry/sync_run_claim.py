"""Sync run claims: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunClaimStatus(StrEnum):
    """Where a sync run claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunClaim:
    """A sync run claim as the sync run team keeps it."""

    code: str
    name: str
    sample_rate: float
    attributes: dict[str, str]
    amount: float
    threshold: float
    status: SyncRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunClaimStatus) -> bool:
        match self.status:
            case SyncRunClaimStatus.OPEN:
                return next_ == SyncRunClaimStatus.REOPENED
            case SyncRunClaimStatus.IN_REVIEW:
                return next_ == SyncRunClaimStatus.REOPENED
            case SyncRunClaimStatus.RESOLVED:
                match next_:
                    case SyncRunClaimStatus.REOPENED:
                        return True
                return False
            case SyncRunClaimStatus.REOPENED:
                return next_ == SyncRunClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: SyncRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'sync run claim'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(self.amount * self.threshold, 2)

    def copy(self) -> SyncRunClaim:
        return SyncRunClaim(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            attributes=self.attributes,
            amount=self.amount,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_claim(code: str, name: str) -> SyncRunClaim:
    """Starts a sync run claim in status open."""
    return SyncRunClaim(
        code=code,
        name=name,
        sample_rate=0.0,
        attributes={},
        amount=0.0,
        threshold=0.0,
        status=SyncRunClaimStatus.OPEN,
    )


class SyncRunClaimAdjuster(Protocol):
    """One step of the sync run claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunClaim, value: float) -> float: ...


@dataclass
class NameSyncRunClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SyncRunClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSyncRunClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSyncRunClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunClaimAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: SyncRunClaim, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumSyncRunClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSyncRunClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunClaimEngine:
    """Runs the sync run claim steps in order and keeps a trace of each."""

    steps: list[SyncRunClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunClaim) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_claim_engine() -> SyncRunClaimEngine:
    return SyncRunClaimEngine(
        steps=[NameSyncRunClaimAdjuster(factors={"south": 1.14, "central": 1.12}), PercentSyncRunClaimAdjuster(percent=9.1), RoundingSyncRunClaimAdjuster(step=0.05), SyncRunClaimAmountOffsetAdjuster(weight=0.43), MinimumSyncRunClaimAdjuster(minimum=43.2), TieredSyncRunClaimAdjuster(bounds=[5503.0, 6349.0], rates=[1.12, 0.83])],
        trace=[],
        floor=0.2,
        ceiling=77076.4,
    )


@dataclass
class SyncRunClaimReport:
    """Totals of sync run claims by name."""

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


def build_sync_run_claim_report(title: str, items: list[SyncRunClaim], clock: Clock) -> SyncRunClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_sync_run_claim_code(code: str) -> str:
    """Puts a sync run claim code in its canonical SRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRC-"):
        return clean
    return f"SRC-{clean.replace(' ', '-')}"


def sync_run_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def sync_run_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70885.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70885.0:
            break
        spent += amount
        accepted += 1
    return accepted
