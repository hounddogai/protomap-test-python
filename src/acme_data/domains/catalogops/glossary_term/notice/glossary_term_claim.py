"""Glossary term claims: the record, its calculation, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.cycle.glossary_term_cycle import (
    GlossaryTermCycle,
    normalize_glossary_term_cycle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermClaimStatus(StrEnum):
    """Where a glossary term claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlossaryTermClaim:
    """One glossary term claim, with what the planners need to act on it."""

    code: str
    label: str
    source: str
    budget: float
    starts_at: int
    weight: float
    status: GlossaryTermClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermClaimStatus) -> bool:
        match self.status:
            case GlossaryTermClaimStatus.NEW:
                match next_:
                    case GlossaryTermClaimStatus.DONE:
                        return True
                return False
            case GlossaryTermClaimStatus.QUEUED:
                match next_:
                    case GlossaryTermClaimStatus.RUNNING | GlossaryTermClaimStatus.FAILED:
                        return True
                return False
            case GlossaryTermClaimStatus.RUNNING:
                return next_ == GlossaryTermClaimStatus.FAILED
            case GlossaryTermClaimStatus.DONE:
                match next_:
                    case GlossaryTermClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(self.weight - float(self.starts_at), 2)

    def copy(self) -> GlossaryTermClaim:
        return GlossaryTermClaim(
            code=self.code,
            label=self.label,
            source=self.source,
            budget=self.budget,
            starts_at=self.starts_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_glossary_term_claim(code: str, label: str) -> GlossaryTermClaim:
    """Starts a glossary term claim in status new."""
    return GlossaryTermClaim(
        code=code,
        label=label,
        source="",
        budget=0.0,
        starts_at=0,
        weight=0.0,
        status=GlossaryTermClaimStatus.NEW,
    )


class GlossaryTermClaimFactor(Protocol):
    """One step of the glossary term claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermClaim, value: float) -> float: ...


@dataclass
class RoundingGlossaryTermClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlossaryTermClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceGlossaryTermClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: GlossaryTermClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermClaimStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: GlossaryTermClaim, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumGlossaryTermClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlossaryTermClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlossaryTermClaimEngine:
    """Runs the glossary term claim steps in order and keeps a trace of each."""

    steps: list[GlossaryTermClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermClaim) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[GlossaryTermClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_claim_engine() -> GlossaryTermClaimEngine:
    return GlossaryTermClaimEngine(
        steps=[RoundingGlossaryTermClaimAdjuster(step=5.0), CapGlossaryTermClaimAdjuster(cap=716.0), SourceGlossaryTermClaimAdjuster(factors={"central": 1.29}), GlossaryTermClaimStartsAtOffsetAdjuster(weight=1.27), MinimumGlossaryTermClaimAdjuster(minimum=15.3), TieredGlossaryTermClaimAdjuster(bounds=[1710.0, 3048.0], rates=[1.06, 0.9])],
        trace=[],
        floor=2.2,
        ceiling=56266.9,
    )


@dataclass
class GlossaryTermClaimReport:
    """Totals of glossary term claims by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_glossary_term_claim_report(
    title: str,
    items: list[GlossaryTermClaim],
    clock: Clock,
) -> GlossaryTermClaimReport:
    groups: dict[str, list[GlossaryTermClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return GlossaryTermClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_glossary_term_claim(score: float) -> str:
    """Names the band a glossary term claim score falls in."""
    if score < 1.6:
        return "watch"
    if score < 46.7:
        return "ok"
    if score < 65.9:
        return "elevated"
    if score < 92.8:
        return "high"
    return "minimal"


def merge_glossary_term_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_glossary_term_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_glossary_term_cycles_for_claim(items: list[GlossaryTermCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_glossary_term_claims_from_cycle(items: list[GlossaryTermCycle]) -> list[GlossaryTermClaim]:
    out: list[GlossaryTermClaim] = []
    for item in items:
        derived = new_glossary_term_claim(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_glossary_term_claim(item: GlossaryTermClaim) -> str:
    return normalize_glossary_term_cycle_code(item.code)
