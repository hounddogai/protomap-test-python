"""Lenient expectation manifests: the record, its calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientExpectationManifestStatus(StrEnum):
    """Where a lenient expectation manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientExpectationManifest:
    """The record of a lenient expectation manifest and its current status."""

    code: str
    label: str
    grace_days: int
    notes: str
    updated_at: int
    dataset_id: str
    active: bool
    cost: float
    owner_id: str
    status: LenientExpectationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationManifestStatus) -> bool:
        match self.status:
            case LenientExpectationManifestStatus.DRAFT:
                match next_:
                    case LenientExpectationManifestStatus.ACTIVE:
                        return True
                return False
            case LenientExpectationManifestStatus.PENDING:
                return next_ == LenientExpectationManifestStatus.ACTIVE or next_ == LenientExpectationManifestStatus.SUSPENDED
            case LenientExpectationManifestStatus.ACTIVE:
                match next_:
                    case LenientExpectationManifestStatus.SUSPENDED | LenientExpectationManifestStatus.CLOSED:
                        return True
                return False
            case LenientExpectationManifestStatus.SUSPENDED:
                match next_:
                    case LenientExpectationManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(float(self.updated_at) - float(self.grace_days), 2)

    def copy(self) -> LenientExpectationManifest:
        return LenientExpectationManifest(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            notes=self.notes,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            active=self.active,
            cost=self.cost,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_expectation_manifest(code: str, label: str) -> LenientExpectationManifest:
    """Starts a lenient expectation manifest in status draft."""
    return LenientExpectationManifest(
        code=code,
        label=label,
        grace_days=0,
        notes="",
        updated_at=0,
        dataset_id="",
        active=False,
        cost=0.0,
        owner_id="",
        status=LenientExpectationManifestStatus.DRAFT,
    )


class LenientExpectationManifestModifier(Protocol):
    """One step of the lenient expectation manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExpectationManifest, value: float) -> float: ...


@dataclass
class PercentLenientExpectationManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientExpectationManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelLenientExpectationManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientExpectationManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLenientExpectationManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientExpectationManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientExpectationManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExpectationManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientExpectationManifestEngine:
    """Runs the lenient expectation manifest steps in order and keeps a trace of each."""

    steps: list[LenientExpectationManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientExpectationManifest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[LenientExpectationManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_expectation_manifest_engine() -> LenientExpectationManifestEngine:
    return LenientExpectationManifestEngine(
        steps=[PercentLenientExpectationManifestAdjuster(percent=19.5), LabelLenientExpectationManifestAdjuster(factors={"online": 0.8, "central": 0.84}), MinimumLenientExpectationManifestAdjuster(minimum=29.2), TieredLenientExpectationManifestAdjuster(bounds=[2366.0, 4081.0, 5078.0, 6717.0], rates=[1.0, 0.97, 0.97, 0.87])],
        trace=[],
        floor=0.7,
        ceiling=41905.5,
    )


@dataclass
class LenientExpectationManifestReport:
    """Totals of lenient expectation manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_expectation_manifest_report(
    title: str,
    items: list[LenientExpectationManifest],
    clock: Clock,
) -> LenientExpectationManifestReport:
    groups: dict[str, list[LenientExpectationManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientExpectationManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return LenientExpectationManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_expectation_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_lenient_expectation_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
