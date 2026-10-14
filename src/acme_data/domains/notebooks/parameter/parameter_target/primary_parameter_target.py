"""Primary parameter targets: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.mapping.pending_snapshot_profile import (
    normalize_pending_snapshot_profile_code,
)
from acme_data.domains.notebooks.snapshot.mapping.seasonal_snapshot_mapping import SeasonalSnapshotMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryParameterTargetStatus(StrEnum):
    """Where a primary parameter target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryParameterTarget:
    """The record of a primary parameter target and its current status."""

    code: str
    label: str
    schema_version: int
    score: float
    freshness_hours: int
    feature_name: str
    status: PrimaryParameterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryParameterTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryParameterTargetStatus) -> bool:
        match self.status:
            case PrimaryParameterTargetStatus.CREATED:
                match next_:
                    case PrimaryParameterTargetStatus.RETIRED:
                        return True
                return False
            case PrimaryParameterTargetStatus.VALIDATED:
                match next_:
                    case PrimaryParameterTargetStatus.PUBLISHED | PrimaryParameterTargetStatus.RETIRED:
                        return True
                return False
            case PrimaryParameterTargetStatus.PUBLISHED:
                match next_:
                    case PrimaryParameterTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryParameterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary parameter target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(float(self.schema_version) * self.score, 2)

    def copy(self) -> PrimaryParameterTarget:
        return PrimaryParameterTarget(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            score=self.score,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_parameter_target(code: str, label: str) -> PrimaryParameterTarget:
    """Starts a primary parameter target in status created."""
    return PrimaryParameterTarget(
        code=code,
        label=label,
        schema_version=0,
        score=0.0,
        freshness_hours=0,
        feature_name="",
        status=PrimaryParameterTargetStatus.CREATED,
    )


class PrimaryParameterTargetRule(Protocol):
    """A rule a primary parameter target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryParameterTarget) -> list[str]: ...


@dataclass
class PrimaryParameterTargetLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryParameterTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryParameterTargetRequiredFeatureNameRule:
    message: str

    def check(self, item: PrimaryParameterTarget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryParameterTargetSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryParameterTarget) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryParameterTargetCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryParameterTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryParameterTargetCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryParameterTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryParameterTargetValidator:
    """Runs every rule of a primary parameter target."""

    rules: list[PrimaryParameterTargetRule]

    def validate(self, item: PrimaryParameterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryParameterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryParameterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_parameter_target_validator() -> PrimaryParameterTargetValidator:
    return PrimaryParameterTargetValidator(
        rules=[PrimaryParameterTargetLabelLengthRule(max_length=80), PrimaryParameterTargetRequiredFeatureNameRule(message="primary parameter target needs an entry"), PrimaryParameterTargetSchemaVersionRangeRule(min=16, max=64), PrimaryParameterTargetCodePrefixRule(prefix="REF"), PrimaryParameterTargetCodeLengthRule(max_length=120)],
    )


class PrimaryParameterTargetAdjuster(Protocol):
    """One step of the primary parameter target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryParameterTarget, value: float) -> float: ...


@dataclass
class LabelPrimaryParameterTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryParameterTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryParameterTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryParameterTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPrimaryParameterTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryParameterTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryParameterTargetEngine:
    """Runs the primary parameter target steps in order and keeps a trace of each."""

    steps: list[PrimaryParameterTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryParameterTarget) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[PrimaryParameterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_parameter_target_engine(flags: Registry) -> PrimaryParameterTargetEngine:
    return PrimaryParameterTargetEngine(
        steps=[LabelPrimaryParameterTargetAdjuster(factors={"central": 1.33, "south": 0.81, "online": 0.79}), MinimumPrimaryParameterTargetAdjuster(minimum=1.7), FlaggedPrimaryParameterTargetAdjuster(flags=flags, flag="primary-parameter-target-pending", percent=-2.1)],
        trace=[],
        floor=2.4,
        ceiling=25330.9,
    )


@dataclass
class PrimaryParameterTargetReport:
    """Totals of primary parameter targets by label."""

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


def build_primary_parameter_target_report(
    title: str,
    items: list[PrimaryParameterTarget],
    clock: Clock,
) -> PrimaryParameterTargetReport:
    groups: dict[str, list[PrimaryParameterTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryParameterTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PrimaryParameterTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_parameter_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-parameter-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_parameter_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61292.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61292.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_parameter_target(score: float) -> str:
    """Names the band a primary parameter target score falls in."""
    if score < 74.9:
        return "critical"
    if score < 80.5:
        return "ok"
    return "low"


def summarize_seasonal_snapshot_mappings_for_target(items: list[SeasonalSnapshotMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_parameter_targets_from_mapping(
    items: list[SeasonalSnapshotMapping],
) -> list[PrimaryParameterTarget]:
    out: list[PrimaryParameterTarget] = []
    for item in items:
        derived = new_primary_parameter_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def settle_primary_parameter_target(item: PrimaryParameterTarget) -> str:
    return normalize_pending_snapshot_profile_code(item.code)
