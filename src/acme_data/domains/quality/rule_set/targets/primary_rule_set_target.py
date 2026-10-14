"""Primary rule set targets: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.score.check_run_agreement import check_run_agreement_bucket
from acme_data.domains.quality.check_run.score.legacy_check_run_segment import LegacyCheckRunSegment
from acme_data.domains.quality.expectation.preference.capped_expectation_segment import (
    capped_expectation_segment_weight,
)
from acme_data.domains.quality.expectation.preference.expectation_preference import ExpectationPreference
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryRuleSetTargetStatus(StrEnum):
    """Where a primary rule set target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryRuleSetTarget:
    """One primary rule set target, with what the planners need to act on it."""

    code: str
    title: str
    margin: float
    external_ref: str
    archived: bool
    created_at: int
    owner_id: str
    checksum: str
    ceiling: float
    currency: str
    quantity: int
    status: PrimaryRuleSetTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRuleSetTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRuleSetTargetStatus) -> bool:
        match self.status:
            case PrimaryRuleSetTargetStatus.CREATED:
                return next_ == PrimaryRuleSetTargetStatus.VALIDATED or next_ == PrimaryRuleSetTargetStatus.PUBLISHED
            case PrimaryRuleSetTargetStatus.VALIDATED:
                return next_ == PrimaryRuleSetTargetStatus.RETIRED
            case PrimaryRuleSetTargetStatus.PUBLISHED:
                match next_:
                    case PrimaryRuleSetTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRuleSetTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rule set target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(self.margin * float(self.quantity), 2)

    def copy(self) -> PrimaryRuleSetTarget:
        return PrimaryRuleSetTarget(
            code=self.code,
            title=self.title,
            margin=self.margin,
            external_ref=self.external_ref,
            archived=self.archived,
            created_at=self.created_at,
            owner_id=self.owner_id,
            checksum=self.checksum,
            ceiling=self.ceiling,
            currency=self.currency,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_rule_set_target(code: str, title: str) -> PrimaryRuleSetTarget:
    """Starts a primary rule set target in status created."""
    return PrimaryRuleSetTarget(
        code=code,
        title=title,
        margin=0.0,
        external_ref="",
        archived=False,
        created_at=0,
        owner_id="",
        checksum="",
        ceiling=0.0,
        currency="",
        quantity=0,
        status=PrimaryRuleSetTargetStatus.CREATED,
    )


class PrimaryRuleSetTargetRule(Protocol):
    """A rule a primary rule set target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRuleSetTarget) -> list[str]: ...


@dataclass
class PrimaryRuleSetTargetCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRuleSetTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRuleSetTargetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRuleSetTarget) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRuleSetTargetRequiredExternalRefRule:
    message: str

    def check(self, item: PrimaryRuleSetTarget) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRuleSetTargetRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRuleSetTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRuleSetTargetCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRuleSetTarget) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRuleSetTargetMarginRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRuleSetTarget) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRuleSetTargetValidator:
    """Runs every rule of a primary rule set target."""

    rules: list[PrimaryRuleSetTargetRule]

    def validate(self, item: PrimaryRuleSetTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryRuleSetTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRuleSetTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rule_set_target_validator() -> PrimaryRuleSetTargetValidator:
    return PrimaryRuleSetTargetValidator(
        rules=[PrimaryRuleSetTargetCodeLengthRule(max_length=1000), PrimaryRuleSetTargetCreatedAtRangeRule(min=32, max=80), PrimaryRuleSetTargetRequiredExternalRefRule(message="primary rule set target needs this field"), PrimaryRuleSetTargetRequiredCodeRule(message="primary rule set target needs a value"), PrimaryRuleSetTargetCeilingRangeRule(min=5.6, max=3170.7), PrimaryRuleSetTargetMarginRangeRule(min=1.9, max=2382.2)],
    )


class PrimaryRuleSetTargetFactor(Protocol):
    """One step of the primary rule set target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRuleSetTarget, value: float) -> float: ...


@dataclass
class RoundingPrimaryRuleSetTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRuleSetTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryRuleSetTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryRuleSetTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryRuleSetTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryRuleSetTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryRuleSetTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryRuleSetTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryRuleSetTargetCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PrimaryRuleSetTarget, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PrimaryRuleSetTargetEngine:
    """Runs the primary rule set target steps in order and keeps a trace of each."""

    steps: list[PrimaryRuleSetTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryRuleSetTarget) -> float:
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

    def evaluate_all(self, items: list[PrimaryRuleSetTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_rule_set_target_engine() -> PrimaryRuleSetTargetEngine:
    return PrimaryRuleSetTargetEngine(
        steps=[RoundingPrimaryRuleSetTargetAdjuster(step=0.5), MinimumPrimaryRuleSetTargetAdjuster(minimum=14.4), TieredPrimaryRuleSetTargetAdjuster(bounds=[59.0, 1218.0, 2430.0, 9479.0], rates=[1.03, 1.01, 0.98, 1.14]), CapPrimaryRuleSetTargetAdjuster(cap=26212.0), PrimaryRuleSetTargetCreatedAtOffsetAdjuster(weight=1.36)],
        trace=[],
        floor=4.1,
        ceiling=28270.1,
    )


@dataclass
class PrimaryRuleSetTargetView:
    """How screens and exports show a primary rule set target."""

    code: str
    title: str
    margin: str
    external_ref: str
    archived: str
    created_at: str
    owner_id: str
    checksum: str
    ceiling_text: str
    currency: str
    quantity: str
    status_label: str


def to_primary_rule_set_target_view(item: PrimaryRuleSetTarget) -> PrimaryRuleSetTargetView:
    return PrimaryRuleSetTargetView(
        code=truncate(item.code, 80),
        title=item.title,
        margin=format(item.margin, ".2f"),
        external_ref=truncate(item.external_ref, 40),
        archived=f"{item.archived}",
        created_at=str(item.created_at),
        owner_id=truncate(item.owner_id, 40),
        checksum=truncate(item.checksum, 80),
        ceiling_text=format(item.ceiling, ".2f"),
        currency=truncate(item.currency, 40),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rule_set_target_views(items: list[PrimaryRuleSetTarget]) -> list[PrimaryRuleSetTargetView]:
    views: list[PrimaryRuleSetTargetView] = []
    for item in items:
        views.append(to_primary_rule_set_target_view(item))
    return views


def sum_primary_rule_set_target_view(view: PrimaryRuleSetTargetView) -> float:
    parsed_margin = float(view.margin)
    parsed_created_at = int(view.created_at)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_margin + float(parsed_created_at) + parsed_ceiling


def primary_rule_set_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_rule_set_target_code(code: str) -> str:
    """Puts a primary rule set target code in its canonical PRST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRST-"):
        return clean
    return f"PRST-{clean.replace(' ', '-')}"


def classify_primary_rule_set_target(score: float) -> str:
    """Names the band a primary rule set target score falls in."""
    if score < 11.9:
        return "elevated"
    if score < 81.0:
        return "low"
    return "minimal"


def summarize_expectation_preferences_for_target(items: list[ExpectationPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_primary_rule_set_targets_from_preference(
    items: list[ExpectationPreference],
) -> list[PrimaryRuleSetTarget]:
    out: list[PrimaryRuleSetTarget] = []
    for item in items:
        derived = new_primary_rule_set_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_primary_rule_set_target(item: PrimaryRuleSetTarget) -> float:
    return capped_expectation_segment_weight(3, True)


def summarize_legacy_check_run_segments_for_target(items: list[LegacyCheckRunSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_primary_rule_set_targets_from_segment(items: list[LegacyCheckRunSegment]) -> list[PrimaryRuleSetTarget]:
    out: list[PrimaryRuleSetTarget] = []
    for item in items:
        derived = new_primary_rule_set_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_primary_rule_set_target(item: PrimaryRuleSetTarget) -> str:
    return check_run_agreement_bucket(item.projected_volume())
