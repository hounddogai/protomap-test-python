"""Parameter mappings: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterMappingStatus(StrEnum):
    """Where a parameter mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterMapping:
    """The record of a parameter mapping and its current status."""

    code: str
    label: str
    active: bool
    sample_rate: float
    weight: float
    expires_at: int
    status: ParameterMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterMappingStatus) -> bool:
        match self.status:
            case ParameterMappingStatus.REQUESTED:
                return next_ == ParameterMappingStatus.REVOKED
            case ParameterMappingStatus.GRANTED:
                match next_:
                    case ParameterMappingStatus.EXPIRED:
                        return True
                return False
            case ParameterMappingStatus.REVOKED:
                match next_:
                    case ParameterMappingStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.expires_at) * self.weight, 2)

    def copy(self) -> ParameterMapping:
        return ParameterMapping(
            code=self.code,
            label=self.label,
            active=self.active,
            sample_rate=self.sample_rate,
            weight=self.weight,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_parameter_mapping(code: str, label: str) -> ParameterMapping:
    """Starts a parameter mapping in status requested."""
    return ParameterMapping(
        code=code,
        label=label,
        active=False,
        sample_rate=0.0,
        weight=0.0,
        expires_at=0,
        status=ParameterMappingStatus.REQUESTED,
    )


class ParameterMappingRule(Protocol):
    """A rule a parameter mapping must pass. Check returns its problems, or none."""

    def check(self, item: ParameterMapping) -> list[str]: ...


@dataclass
class ParameterMappingExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ParameterMapping) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterMappingCodePrefixRule:
    prefix: str

    def check(self, item: ParameterMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterMappingRequiredCodeRule:
    message: str

    def check(self, item: ParameterMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterMappingValidator:
    """Runs every rule of a parameter mapping."""

    rules: list[ParameterMappingRule]

    def validate(self, item: ParameterMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_mapping_validator() -> ParameterMappingValidator:
    return ParameterMappingValidator(
        rules=[ParameterMappingExpiresAtRangeRule(min=1000, max=86400), ParameterMappingCodePrefixRule(prefix="OPS"), ParameterMappingRequiredCodeRule(message="parameter mapping needs a value")],
    )


class ParameterMappingFactor(Protocol):
    """One step of the parameter mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterMapping, value: float) -> float: ...


@dataclass
class CapParameterMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterMappingExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ParameterMapping, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class LabelParameterMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ParameterMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredParameterMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumParameterMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedParameterMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterMappingEngine:
    """Runs the parameter mapping steps in order and keeps a trace of each."""

    steps: list[ParameterMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ParameterMapping) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ParameterMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_parameter_mapping_engine(flags: Registry) -> ParameterMappingEngine:
    return ParameterMappingEngine(
        steps=[CapParameterMappingAdjuster(cap=19886.0), ParameterMappingExpiresAtOffsetAdjuster(weight=1.46), LabelParameterMappingAdjuster(factors={"north": 0.85, "east": 0.87, "south": 0.87}), TieredParameterMappingAdjuster(bounds=[1288.0, 3446.0, 6818.0, 6838.0], rates=[0.98, 1.12, 1.1, 1.19]), MinimumParameterMappingAdjuster(minimum=38.9), FlaggedParameterMappingAdjuster(flags=flags, flag="parameter-mapping-manual", percent=-8.6)],
        trace=[],
        floor=0.9,
        ceiling=86924.5,
    )


@dataclass
class ParameterMappingReport:
    """Totals of parameter mappings by label."""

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


def build_parameter_mapping_report(
    title: str,
    items: list[ParameterMapping],
    clock: Clock,
) -> ParameterMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ParameterMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_parameter_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_parameter_mapping(score: float) -> str:
    """Names the band a parameter mapping score falls in."""
    if score < 46.2:
        return "medium"
    if score < 57.0:
        return "watch"
    return "minimal"


def normalize_parameter_mapping_code(code: str) -> str:
    """Puts a parameter mapping code in its canonical PM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PM-"):
        return clean
    return f"PM-{clean.replace(' ', '-')}"


def parameter_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84154.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84154.0:
            break
        spent += amount
        accepted += 1
    return accepted
