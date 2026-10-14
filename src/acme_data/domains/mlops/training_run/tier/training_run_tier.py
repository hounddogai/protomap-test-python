"""Training run tiers: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.mapping.feature_view_rollup import FeatureViewRollup
from acme_data.domains.mlops.feature_view.mapping.lenient_feature_view_snapshot import (
    classify_lenient_feature_view_snapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunTierStatus(StrEnum):
    """Where a training run tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunTier:
    """A training run tier as the training run team keeps it."""

    code: str
    title: str
    bytes_scanned: int
    owner_id: str
    timezone: str
    job_id: str
    attributes: dict[str, str]
    pinned: bool
    source: str
    cost: float
    status: TrainingRunTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunTierStatus) -> bool:
        match self.status:
            case TrainingRunTierStatus.IDLE:
                match next_:
                    case TrainingRunTierStatus.DRAINING:
                        return True
                return False
            case TrainingRunTierStatus.WARMING:
                return next_ == TrainingRunTierStatus.STOPPED
            case TrainingRunTierStatus.READY:
                return next_ == TrainingRunTierStatus.DRAINING or next_ == TrainingRunTierStatus.STOPPED
            case TrainingRunTierStatus.DRAINING:
                return next_ == TrainingRunTierStatus.STOPPED
        return False

    def move_to(self, next_: TrainingRunTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.cost + float(self.bytes_scanned), 2)

    def copy(self) -> TrainingRunTier:
        return TrainingRunTier(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            owner_id=self.owner_id,
            timezone=self.timezone,
            job_id=self.job_id,
            attributes=self.attributes,
            pinned=self.pinned,
            source=self.source,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_training_run_tier(code: str, title: str) -> TrainingRunTier:
    """Starts a training run tier in status idle."""
    return TrainingRunTier(
        code=code,
        title=title,
        bytes_scanned=0,
        owner_id="",
        timezone="",
        job_id="",
        attributes={},
        pinned=False,
        source="",
        cost=0.0,
        status=TrainingRunTierStatus.IDLE,
    )


class TrainingRunTierRule(Protocol):
    """A rule a training run tier must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunTier) -> list[str]: ...


@dataclass
class TrainingRunTierCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunTierCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunTierRequiredOwnerIdRule:
    message: str

    def check(self, item: TrainingRunTier) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunTierValidator:
    """Runs every rule of a training run tier."""

    rules: list[TrainingRunTierRule]

    def validate(self, item: TrainingRunTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_tier_validator() -> TrainingRunTierValidator:
    return TrainingRunTierValidator(
        rules=[TrainingRunTierCodeLengthRule(max_length=120), TrainingRunTierCodePrefixRule(prefix="Q"), TrainingRunTierRequiredOwnerIdRule(message="training run tier needs an entry")],
    )


class TrainingRunTierStep(Protocol):
    """One step of the training run tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunTier, value: float) -> float: ...


@dataclass
class RoundingTrainingRunTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TrainingRunTierCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TrainingRunTier, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class TieredTrainingRunTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTrainingRunTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTrainingRunTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TrainingRunTierEngine:
    """Runs the training run tier steps in order and keeps a trace of each."""

    steps: list[TrainingRunTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TrainingRunTier) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_training_run_tier_engine() -> TrainingRunTierEngine:
    return TrainingRunTierEngine(
        steps=[RoundingTrainingRunTierAdjuster(step=0.1), TrainingRunTierCostOffsetAdjuster(weight=1.52), TieredTrainingRunTierAdjuster(bounds=[2095.0, 7640.0], rates=[0.86, 1.14]), CapTrainingRunTierAdjuster(cap=41252.0), PercentTrainingRunTierAdjuster(percent=-13.5)],
        trace=[],
        floor=0.3,
        ceiling=66184.1,
    )


@dataclass
class TrainingRunTierReport:
    """Totals of training run tiers by source."""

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


def build_training_run_tier_report(title: str, items: list[TrainingRunTier], clock: Clock) -> TrainingRunTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_training_run_tier_code(code: str) -> str:
    """Puts a training run tier code in its canonical TRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRT-"):
        return clean
    return f"TRT-{clean.replace(' ', '-')}"


def probe_training_run_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_training_run_tier(score: float) -> str:
    """Names the band a training run tier score falls in."""
    if score < 44.0:
        return "minimal"
    if score < 49.8:
        return "ok"
    if score < 65.6:
        return "elevated"
    if score < 85.6:
        return "high"
    return "critical"


def summarize_feature_view_rollups_for_tier(items: list[FeatureViewRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_training_run_tiers_from_rollup(items: list[FeatureViewRollup]) -> list[TrainingRunTier]:
    out: list[TrainingRunTier] = []
    for item in items:
        derived = new_training_run_tier(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_training_run_tier(item: TrainingRunTier) -> str:
    return classify_lenient_feature_view_snapshot(item.effective_total())
