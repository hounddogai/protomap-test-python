"""Rolling sync run cycles: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.group.primary_backfill_baseline import (
    PrimaryBackfillBaseline,
    normalize_primary_backfill_baseline_code,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingSyncRunCycleStatus(StrEnum):
    """Where a rolling sync run cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingSyncRunCycle:
    """The record of a rolling sync run cycle and its current status."""

    code: str
    name: str
    budget: float
    source: str
    pinned: bool
    accuracy: float
    score: float
    floor_value: float
    status: RollingSyncRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSyncRunCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingSyncRunCycleStatus) -> bool:
        match self.status:
            case RollingSyncRunCycleStatus.IDLE:
                match next_:
                    case RollingSyncRunCycleStatus.DRAINING:
                        return True
                return False
            case RollingSyncRunCycleStatus.WARMING:
                match next_:
                    case RollingSyncRunCycleStatus.READY:
                        return True
                return False
            case RollingSyncRunCycleStatus.READY:
                match next_:
                    case RollingSyncRunCycleStatus.DRAINING | RollingSyncRunCycleStatus.STOPPED:
                        return True
                return False
            case RollingSyncRunCycleStatus.DRAINING:
                match next_:
                    case RollingSyncRunCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingSyncRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling sync run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(self.score - self.floor_value, 2)

    def copy(self) -> RollingSyncRunCycle:
        return RollingSyncRunCycle(
            code=self.code,
            name=self.name,
            budget=self.budget,
            source=self.source,
            pinned=self.pinned,
            accuracy=self.accuracy,
            score=self.score,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_sync_run_cycle(code: str, name: str) -> RollingSyncRunCycle:
    """Starts a rolling sync run cycle in status idle."""
    return RollingSyncRunCycle(
        code=code,
        name=name,
        budget=0.0,
        source="",
        pinned=False,
        accuracy=0.0,
        score=0.0,
        floor_value=0.0,
        status=RollingSyncRunCycleStatus.IDLE,
    )


class RollingSyncRunCycleRule(Protocol):
    """A rule a rolling sync run cycle must pass. Check returns its problems, or none."""

    def check(self, item: RollingSyncRunCycle) -> list[str]: ...


@dataclass
class RollingSyncRunCycleRequiredNameRule:
    message: str

    def check(self, item: RollingSyncRunCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: RollingSyncRunCycle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSyncRunCycleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RollingSyncRunCycle) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RollingSyncRunCycleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingSyncRunCycle) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class RollingSyncRunCycleSourceLengthRule:
    max_length: int

    def check(self, item: RollingSyncRunCycle) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSyncRunCycleValidator:
    """Runs every rule of a rolling sync run cycle."""

    rules: list[RollingSyncRunCycleRule]

    def validate(self, item: RollingSyncRunCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSyncRunCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSyncRunCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_sync_run_cycle_validator() -> RollingSyncRunCycleValidator:
    return RollingSyncRunCycleValidator(
        rules=[RollingSyncRunCycleRequiredNameRule(message="rolling sync run cycle needs an entry"), RollingSyncRunCycleScoreRangeRule(min=1.8, max=3004.3), RollingSyncRunCycleBudgetRangeRule(min=7.4, max=2348.7), RollingSyncRunCycleAccuracyRangeRule(min=2.0, max=1258.6), RollingSyncRunCycleSourceLengthRule(max_length=16)],
    )


@dataclass
class RollingSyncRunCycleView:
    """How screens and exports show a rolling sync run cycle."""

    code: str
    name: str
    budget: str
    source_text: str
    pinned: str
    accuracy: str
    score: str
    floor_value: str
    status_label: str


def to_rolling_sync_run_cycle_view(item: RollingSyncRunCycle) -> RollingSyncRunCycleView:
    return RollingSyncRunCycleView(
        code=item.code,
        name=truncate(item.name, 40),
        budget=format(item.budget, ".2f"),
        source_text=item.source,
        pinned=f"{item.pinned}",
        accuracy=format(item.accuracy, ".2f"),
        score=format(item.score, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_sync_run_cycle_views(items: list[RollingSyncRunCycle]) -> list[RollingSyncRunCycleView]:
    views: list[RollingSyncRunCycleView] = []
    for item in items:
        views.append(to_rolling_sync_run_cycle_view(item))
    return views


def sum_rolling_sync_run_cycle_view(view: RollingSyncRunCycleView) -> float:
    parsed_budget = float(view.budget)
    parsed_accuracy = float(view.accuracy)
    parsed_score = float(view.score)
    return parsed_budget + parsed_accuracy + parsed_score


def rolling_sync_run_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def rolling_sync_run_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_rolling_sync_run_cycle_code(code: str) -> str:
    """Puts a rolling sync run cycle code in its canonical RSRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRC-"):
        return clean
    return f"RSRC-{clean.replace(' ', '-')}"


def probe_rolling_sync_run_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-sync-run-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_backfill_baselines_for_cycle(items: list[PrimaryBackfillBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rolling_sync_run_cycles_from_baseline(items: list[PrimaryBackfillBaseline]) -> list[RollingSyncRunCycle]:
    out: list[RollingSyncRunCycle] = []
    for item in items:
        derived = new_rolling_sync_run_cycle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_rolling_sync_run_cycle(item: RollingSyncRunCycle) -> str:
    return normalize_primary_backfill_baseline_code(item.code)
