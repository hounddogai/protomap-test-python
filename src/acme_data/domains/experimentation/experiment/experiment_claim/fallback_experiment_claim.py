"""Fallback experiment claims: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackExperimentClaimStatus(StrEnum):
    """Where a fallback experiment claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackExperimentClaim:
    """The record of a fallback experiment claim and its current status."""

    code: str
    title: str
    source: str
    model_id: str
    margin: float
    owner_id: str
    sequence: int
    ceiling: float
    limit: int
    freshness_hours: int
    status: FallbackExperimentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExperimentClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackExperimentClaimStatus) -> bool:
        match self.status:
            case FallbackExperimentClaimStatus.PLANNED:
                return next_ == FallbackExperimentClaimStatus.SCHEDULED or next_ == FallbackExperimentClaimStatus.IN_PROGRESS
            case FallbackExperimentClaimStatus.SCHEDULED:
                return next_ == FallbackExperimentClaimStatus.IN_PROGRESS or next_ == FallbackExperimentClaimStatus.CANCELLED
            case FallbackExperimentClaimStatus.IN_PROGRESS:
                match next_:
                    case FallbackExperimentClaimStatus.COMPLETED | FallbackExperimentClaimStatus.CANCELLED:
                        return True
                return False
            case FallbackExperimentClaimStatus.COMPLETED:
                match next_:
                    case FallbackExperimentClaimStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExperimentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback experiment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(self.margin + self.ceiling, 2)

    def copy(self) -> FallbackExperimentClaim:
        return FallbackExperimentClaim(
            code=self.code,
            title=self.title,
            source=self.source,
            model_id=self.model_id,
            margin=self.margin,
            owner_id=self.owner_id,
            sequence=self.sequence,
            ceiling=self.ceiling,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_experiment_claim(code: str, title: str) -> FallbackExperimentClaim:
    """Starts a fallback experiment claim in status planned."""
    return FallbackExperimentClaim(
        code=code,
        title=title,
        source="",
        model_id="",
        margin=0.0,
        owner_id="",
        sequence=0,
        ceiling=0.0,
        limit=0,
        freshness_hours=0,
        status=FallbackExperimentClaimStatus.PLANNED,
    )


class FallbackExperimentClaimRule(Protocol):
    """A rule a fallback experiment claim must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExperimentClaim) -> list[str]: ...


@dataclass
class FallbackExperimentClaimCodeLengthRule:
    max_length: int

    def check(self, item: FallbackExperimentClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExperimentClaimRequiredCodeRule:
    message: str

    def check(self, item: FallbackExperimentClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExperimentClaimRequiredSourceRule:
    message: str

    def check(self, item: FallbackExperimentClaim) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExperimentClaimSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExperimentClaim) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExperimentClaimValidator:
    """Runs every rule of a fallback experiment claim."""

    rules: list[FallbackExperimentClaimRule]

    def validate(self, item: FallbackExperimentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackExperimentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExperimentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_experiment_claim_validator() -> FallbackExperimentClaimValidator:
    return FallbackExperimentClaimValidator(
        rules=[FallbackExperimentClaimCodeLengthRule(max_length=32), FallbackExperimentClaimRequiredCodeRule(message="fallback experiment claim needs a value"), FallbackExperimentClaimRequiredSourceRule(message="fallback experiment claim needs this field"), FallbackExperimentClaimSequenceRangeRule(min=64, max=120)],
    )


class FallbackExperimentClaimAdjuster(Protocol):
    """One step of the fallback experiment claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExperimentClaim, value: float) -> float: ...


@dataclass
class PercentFallbackExperimentClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackExperimentClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackExperimentClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackExperimentClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceFallbackExperimentClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: FallbackExperimentClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedFallbackExperimentClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackExperimentClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackExperimentClaimEngine:
    """Runs the fallback experiment claim steps in order and keeps a trace of each."""

    steps: list[FallbackExperimentClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackExperimentClaim) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[FallbackExperimentClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_experiment_claim_engine(flags: Registry) -> FallbackExperimentClaimEngine:
    return FallbackExperimentClaimEngine(
        steps=[PercentFallbackExperimentClaimAdjuster(percent=20.8), RoundingFallbackExperimentClaimAdjuster(step=0.5), SourceFallbackExperimentClaimAdjuster(factors={"north": 1.32}), FlaggedFallbackExperimentClaimAdjuster(flags=flags, flag="fallback-experiment-claim-global", percent=7.3)],
        trace=[],
        floor=1.9,
        ceiling=48867.7,
    )


@dataclass
class FallbackExperimentClaimView:
    """How screens and exports show a fallback experiment claim."""

    code: str
    title_text: str
    source_text: str
    model_id: str
    margin: str
    owner_id: str
    sequence: str
    ceiling: str
    limit_text: str
    freshness_hours: str
    status_label: str


def to_fallback_experiment_claim_view(item: FallbackExperimentClaim) -> FallbackExperimentClaimView:
    return FallbackExperimentClaimView(
        code=item.code,
        title_text=item.title,
        source_text=item.source,
        model_id=item.model_id,
        margin=format(item.margin, ".2f"),
        owner_id=truncate(item.owner_id, 120),
        sequence=str(item.sequence),
        ceiling=format(item.ceiling, ".2f"),
        limit_text=str(item.limit),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_experiment_claim_views(items: list[FallbackExperimentClaim]) -> list[FallbackExperimentClaimView]:
    views: list[FallbackExperimentClaimView] = []
    for item in items:
        views.append(to_fallback_experiment_claim_view(item))
    return views


def sum_fallback_experiment_claim_view(view: FallbackExperimentClaimView) -> float:
    parsed_margin = float(view.margin)
    parsed_sequence = int(view.sequence)
    parsed_ceiling = float(view.ceiling)
    return parsed_margin + float(parsed_sequence) + parsed_ceiling


def normalize_fallback_experiment_claim_code(code: str) -> str:
    """Puts a fallback experiment claim code in its canonical FEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FEC-"):
        return clean
    return f"FEC-{clean.replace(' ', '-')}"


def fallback_experiment_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_fallback_experiment_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
