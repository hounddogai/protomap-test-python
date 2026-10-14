"""Weighted analysis manifests: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.window.guardrail_snapshot import (
    GuardrailSnapshot,
    classify_guardrail_snapshot,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedAnalysisManifestStatus(StrEnum):
    """Where a weighted analysis manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedAnalysisManifest:
    """The record of a weighted analysis manifest and its current status."""

    code: str
    label: str
    region: str
    duration_minutes: int
    unit: str
    expires_at: int
    status: WeightedAnalysisManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAnalysisManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedAnalysisManifestStatus) -> bool:
        match self.status:
            case WeightedAnalysisManifestStatus.IDLE:
                match next_:
                    case WeightedAnalysisManifestStatus.READY:
                        return True
                return False
            case WeightedAnalysisManifestStatus.WARMING:
                match next_:
                    case WeightedAnalysisManifestStatus.STOPPED:
                        return True
                return False
            case WeightedAnalysisManifestStatus.READY:
                match next_:
                    case WeightedAnalysisManifestStatus.DRAINING | WeightedAnalysisManifestStatus.STOPPED:
                        return True
                return False
            case WeightedAnalysisManifestStatus.DRAINING:
                return next_ == WeightedAnalysisManifestStatus.STOPPED
        return False

    def move_to(self, next_: WeightedAnalysisManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted analysis manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.expires_at) * float(self.duration_minutes), 2)

    def copy(self) -> WeightedAnalysisManifest:
        return WeightedAnalysisManifest(
            code=self.code,
            label=self.label,
            region=self.region,
            duration_minutes=self.duration_minutes,
            unit=self.unit,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_analysis_manifest(code: str, label: str) -> WeightedAnalysisManifest:
    """Starts a weighted analysis manifest in status idle."""
    return WeightedAnalysisManifest(
        code=code,
        label=label,
        region="",
        duration_minutes=0,
        unit="",
        expires_at=0,
        status=WeightedAnalysisManifestStatus.IDLE,
    )


class WeightedAnalysisManifestRule(Protocol):
    """A rule a weighted analysis manifest must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAnalysisManifest) -> list[str]: ...


@dataclass
class WeightedAnalysisManifestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAnalysisManifest) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class WeightedAnalysisManifestRegionLengthRule:
    max_length: int

    def check(self, item: WeightedAnalysisManifest) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAnalysisManifestRequiredCodeRule:
    message: str

    def check(self, item: WeightedAnalysisManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisManifestCodeLengthRule:
    max_length: int

    def check(self, item: WeightedAnalysisManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAnalysisManifestValidator:
    """Runs every rule of a weighted analysis manifest."""

    rules: list[WeightedAnalysisManifestRule]

    def validate(self, item: WeightedAnalysisManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedAnalysisManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAnalysisManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_analysis_manifest_validator() -> WeightedAnalysisManifestValidator:
    return WeightedAnalysisManifestValidator(
        rules=[WeightedAnalysisManifestExpiresAtRangeRule(min=80, max=120), WeightedAnalysisManifestRegionLengthRule(max_length=3600), WeightedAnalysisManifestRequiredCodeRule(message="weighted analysis manifest needs an entry"), WeightedAnalysisManifestCodeLengthRule(max_length=16)],
    )


class WeightedAnalysisManifestModifier(Protocol):
    """One step of the weighted analysis manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAnalysisManifest, value: float) -> float: ...


@dataclass
class RegionWeightedAnalysisManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedAnalysisManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedAnalysisManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedAnalysisManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedAnalysisManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedAnalysisManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedAnalysisManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAnalysisManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredWeightedAnalysisManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedAnalysisManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedAnalysisManifestEngine:
    """Runs the weighted analysis manifest steps in order and keeps a trace of each."""

    steps: list[WeightedAnalysisManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedAnalysisManifest) -> float:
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

    def evaluate_all(self, items: list[WeightedAnalysisManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_analysis_manifest_engine() -> WeightedAnalysisManifestEngine:
    return WeightedAnalysisManifestEngine(
        steps=[RegionWeightedAnalysisManifestAdjuster(factors={"south": 1.0, "online": 0.83}), MinimumWeightedAnalysisManifestAdjuster(minimum=24.4), CapWeightedAnalysisManifestAdjuster(cap=41281.0), RoundingWeightedAnalysisManifestAdjuster(step=0.25), TieredWeightedAnalysisManifestAdjuster(bounds=[1254.0, 1404.0, 1724.0, 7688.0], rates=[0.91, 1.06, 0.85, 0.88])],
        trace=[],
        floor=4.6,
        ceiling=17510.6,
    )


def normalize_weighted_analysis_manifest_code(code: str) -> str:
    """Puts a weighted analysis manifest code in its canonical WAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WAM-"):
        return clean
    return f"WAM-{clean.replace(' ', '-')}"


def merge_weighted_analysis_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_analysis_manifest(score: float) -> str:
    """Names the band a weighted analysis manifest score falls in."""
    if score < 50.6:
        return "medium"
    if score < 64.5:
        return "high"
    if score < 84.8:
        return "watch"
    return "elevated"


def summarize_guardrail_snapshots_for_manifest(items: list[GuardrailSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_analysis_manifests_from_snapshot(
    items: list[GuardrailSnapshot],
) -> list[WeightedAnalysisManifest]:
    out: list[WeightedAnalysisManifest] = []
    for item in items:
        derived = new_weighted_analysis_manifest(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_weighted_analysis_manifest(item: WeightedAnalysisManifest) -> str:
    return classify_guardrail_snapshot(item.weighted_total())
