"""Capped replay manifests: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedReplayManifestStatus(StrEnum):
    """Where a capped replay manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedReplayManifest:
    """A capped replay manifest. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    grace_days: int
    segment: str
    dataset_id: str
    window_days: int
    amount: float
    status: CappedReplayManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedReplayManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedReplayManifestStatus) -> bool:
        match self.status:
            case CappedReplayManifestStatus.REQUESTED:
                return next_ == CappedReplayManifestStatus.REVOKED
            case CappedReplayManifestStatus.GRANTED:
                match next_:
                    case CappedReplayManifestStatus.EXPIRED:
                        return True
                return False
            case CappedReplayManifestStatus.REVOKED:
                return next_ == CappedReplayManifestStatus.EXPIRED
        return False

    def move_to(self, next_: CappedReplayManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped replay manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(float(self.grace_days) - self.amount, 2)

    def copy(self) -> CappedReplayManifest:
        return CappedReplayManifest(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            grace_days=self.grace_days,
            segment=self.segment,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_replay_manifest(code: str, label: str) -> CappedReplayManifest:
    """Starts a capped replay manifest in status requested."""
    return CappedReplayManifest(
        code=code,
        label=label,
        quantity=0,
        grace_days=0,
        segment="",
        dataset_id="",
        window_days=0,
        amount=0.0,
        status=CappedReplayManifestStatus.REQUESTED,
    )


class CappedReplayManifestRule(Protocol):
    """A rule a capped replay manifest must pass. Check returns its problems, or none."""

    def check(self, item: CappedReplayManifest) -> list[str]: ...


@dataclass
class CappedReplayManifestRequiredSegmentRule:
    message: str

    def check(self, item: CappedReplayManifest) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayManifestCodePrefixRule:
    prefix: str

    def check(self, item: CappedReplayManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedReplayManifestRequiredCodeRule:
    message: str

    def check(self, item: CappedReplayManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayManifestValidator:
    """Runs every rule of a capped replay manifest."""

    rules: list[CappedReplayManifestRule]

    def validate(self, item: CappedReplayManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedReplayManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedReplayManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_replay_manifest_validator() -> CappedReplayManifestValidator:
    return CappedReplayManifestValidator(
        rules=[CappedReplayManifestRequiredSegmentRule(message="capped replay manifest needs an entry"), CappedReplayManifestCodePrefixRule(prefix="Q"), CappedReplayManifestRequiredCodeRule(message="capped replay manifest needs an entry")],
    )


class CappedReplayManifestStep(Protocol):
    """One step of the capped replay manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedReplayManifest, value: float) -> float: ...


@dataclass
class CappedReplayManifestGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: CappedReplayManifest, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TieredCappedReplayManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedReplayManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedReplayManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedReplayManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedReplayManifestEngine:
    """Runs the capped replay manifest steps in order and keeps a trace of each."""

    steps: list[CappedReplayManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedReplayManifest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CappedReplayManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_replay_manifest_engine() -> CappedReplayManifestEngine:
    return CappedReplayManifestEngine(
        steps=[CappedReplayManifestGraceDaysOffsetAdjuster(weight=1.39), TieredCappedReplayManifestAdjuster(bounds=[1705.0, 4756.0], rates=[1.04, 1.17]), PercentCappedReplayManifestAdjuster(percent=-15.5)],
        trace=[],
        floor=3.8,
        ceiling=45232.8,
    )


@dataclass
class CappedReplayManifestReport:
    """Totals of capped replay manifests by segment."""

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


def build_capped_replay_manifest_report(
    title: str,
    items: list[CappedReplayManifest],
    clock: Clock,
) -> CappedReplayManifestReport:
    groups: dict[str, list[CappedReplayManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedReplayManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return CappedReplayManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_replay_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94754.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94754.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_replay_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
