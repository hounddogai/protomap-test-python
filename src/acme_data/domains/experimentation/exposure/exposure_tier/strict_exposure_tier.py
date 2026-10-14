"""Strict exposure tiers: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictExposureTierStatus(StrEnum):
    """Where a strict exposure tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictExposureTier:
    """One strict exposure tier, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    threshold: float
    summary: str
    status: StrictExposureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExposureTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictExposureTierStatus) -> bool:
        match self.status:
            case StrictExposureTierStatus.REQUESTED:
                return next_ == StrictExposureTierStatus.GRANTED or next_ == StrictExposureTierStatus.EXPIRED
            case StrictExposureTierStatus.GRANTED:
                match next_:
                    case StrictExposureTierStatus.EXPIRED:
                        return True
                return False
            case StrictExposureTierStatus.REVOKED:
                match next_:
                    case StrictExposureTierStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExposureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict exposure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict exposure tier'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> StrictExposureTier:
        return StrictExposureTier(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_exposure_tier(code: str, label: str) -> StrictExposureTier:
    """Starts a strict exposure tier in status requested."""
    return StrictExposureTier(
        code=code,
        label=label,
        dataset_id="",
        threshold=0.0,
        summary="",
        status=StrictExposureTierStatus.REQUESTED,
    )


class StrictExposureTierRule(Protocol):
    """A rule a strict exposure tier must pass. Check returns its problems, or none."""

    def check(self, item: StrictExposureTier) -> list[str]: ...


@dataclass
class StrictExposureTierCodeLengthRule:
    max_length: int

    def check(self, item: StrictExposureTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExposureTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictExposureTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class StrictExposureTierRequiredCodeRule:
    message: str

    def check(self, item: StrictExposureTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExposureTierRequiredDatasetIdRule:
    message: str

    def check(self, item: StrictExposureTier) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExposureTierValidator:
    """Runs every rule of a strict exposure tier."""

    rules: list[StrictExposureTierRule]

    def validate(self, item: StrictExposureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictExposureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExposureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_exposure_tier_validator() -> StrictExposureTierValidator:
    return StrictExposureTierValidator(
        rules=[StrictExposureTierCodeLengthRule(max_length=255), StrictExposureTierAllowedCodeRule(allowed=[]), StrictExposureTierRequiredCodeRule(message="strict exposure tier needs this field"), StrictExposureTierRequiredDatasetIdRule(message="strict exposure tier needs a value")],
    )


class StrictExposureTierModifier(Protocol):
    """One step of the strict exposure tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExposureTier, value: float) -> float: ...


@dataclass
class RoundingStrictExposureTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictExposureTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictExposureTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictExposureTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictExposureTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictExposureTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictExposureTierThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: StrictExposureTier, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class StrictExposureTierEngine:
    """Runs the strict exposure tier steps in order and keeps a trace of each."""

    steps: list[StrictExposureTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictExposureTier) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StrictExposureTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_exposure_tier_engine() -> StrictExposureTierEngine:
    return StrictExposureTierEngine(
        steps=[RoundingStrictExposureTierAdjuster(step=5.0), PercentStrictExposureTierAdjuster(percent=15.6), CapStrictExposureTierAdjuster(cap=36066.0), StrictExposureTierThresholdOffsetAdjuster(weight=1.13)],
        trace=[],
        floor=0.9,
        ceiling=35514.1,
    )


@dataclass
class StrictExposureTierReport:
    """Totals of strict exposure tiers by label."""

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


def build_strict_exposure_tier_report(
    title: str,
    items: list[StrictExposureTier],
    clock: Clock,
) -> StrictExposureTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictExposureTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_exposure_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_exposure_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_strict_exposure_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_exposure_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32052.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32052.0:
            break
        spent += amount
        accepted += 1
    return accepted
