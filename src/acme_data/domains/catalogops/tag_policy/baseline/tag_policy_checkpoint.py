"""Tag policy checkpoints: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.adjustment.adaptive_glossary_term_template import (
    AdaptiveGlossaryTermTemplate,
)
from acme_data.domains.catalogops.glossary_term.adjustment.tiered_glossary_term_bundle import (
    tiered_glossary_term_bundle_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TagPolicyCheckpointStatus(StrEnum):
    """Where a tag policy checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TagPolicyCheckpoint:
    """A tag policy checkpoint as the tag policy team keeps it."""

    code: str
    name: str
    revision: int
    amount: float
    accuracy: float
    status: TagPolicyCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyCheckpointStatus) -> bool:
        match self.status:
            case TagPolicyCheckpointStatus.OPEN:
                return next_ == TagPolicyCheckpointStatus.IN_REVIEW or next_ == TagPolicyCheckpointStatus.ARCHIVED
            case TagPolicyCheckpointStatus.IN_REVIEW:
                match next_:
                    case TagPolicyCheckpointStatus.REOPENED:
                        return True
                return False
            case TagPolicyCheckpointStatus.RESOLVED:
                match next_:
                    case TagPolicyCheckpointStatus.REOPENED:
                        return True
                return False
            case TagPolicyCheckpointStatus.REOPENED:
                return next_ == TagPolicyCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: TagPolicyCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'tag policy checkpoint'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.amount - self.accuracy, 2)

    def copy(self) -> TagPolicyCheckpoint:
        return TagPolicyCheckpoint(
            code=self.code,
            name=self.name,
            revision=self.revision,
            amount=self.amount,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_checkpoint(code: str, name: str) -> TagPolicyCheckpoint:
    """Starts a tag policy checkpoint in status open."""
    return TagPolicyCheckpoint(
        code=code,
        name=name,
        revision=0,
        amount=0.0,
        accuracy=0.0,
        status=TagPolicyCheckpointStatus.OPEN,
    )


class TagPolicyCheckpointRule(Protocol):
    """A rule a tag policy checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyCheckpoint) -> list[str]: ...


@dataclass
class TagPolicyCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyCheckpointRevisionRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyCheckpoint) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class TagPolicyCheckpointAmountRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyCheckpoint) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyCheckpointRequiredNameRule:
    message: str

    def check(self, item: TagPolicyCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyCheckpointValidator:
    """Runs every rule of a tag policy checkpoint."""

    rules: list[TagPolicyCheckpointRule]

    def validate(self, item: TagPolicyCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_checkpoint_validator() -> TagPolicyCheckpointValidator:
    return TagPolicyCheckpointValidator(
        rules=[TagPolicyCheckpointCodeLengthRule(max_length=64), TagPolicyCheckpointRevisionRangeRule(min=86400, max=86400), TagPolicyCheckpointAllowedCodeRule(allowed=["rolling", "default"]), TagPolicyCheckpointAmountRangeRule(min=8.2, max=1307.8), TagPolicyCheckpointRequiredNameRule(message="tag policy checkpoint needs this field")],
    )


class TagPolicyCheckpointFactor(Protocol):
    """One step of the tag policy checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedTagPolicyCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyCheckpointAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: TagPolicyCheckpoint, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class NameTagPolicyCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TagPolicyCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTagPolicyCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TagPolicyCheckpointEngine:
    """Runs the tag policy checkpoint steps in order and keeps a trace of each."""

    steps: list[TagPolicyCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TagPolicyCheckpoint) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[TagPolicyCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tag_policy_checkpoint_engine(flags: Registry) -> TagPolicyCheckpointEngine:
    return TagPolicyCheckpointEngine(
        steps=[FlaggedTagPolicyCheckpointAdjuster(flags=flags, flag="tag-policy-checkpoint-scheduled", percent=0.4), TagPolicyCheckpointAccuracyOffsetAdjuster(weight=0.94), NameTagPolicyCheckpointAdjuster(factors={"west": 0.78, "online": 1.39, "central": 1.33}), TieredTagPolicyCheckpointAdjuster(bounds=[2741.0, 3755.0, 4752.0, 9368.0], rates=[1.0, 0.96, 0.84, 0.98])],
        trace=[],
        floor=4.9,
        ceiling=38835.5,
    )


@dataclass
class TagPolicyCheckpointView:
    """How screens and exports show a tag policy checkpoint."""

    code: str
    name: str
    revision: str
    amount: str
    accuracy_text: str
    status_label: str


def to_tag_policy_checkpoint_view(item: TagPolicyCheckpoint) -> TagPolicyCheckpointView:
    return TagPolicyCheckpointView(
        code=item.code,
        name=item.name,
        revision=str(item.revision),
        amount=format(item.amount, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_checkpoint_views(items: list[TagPolicyCheckpoint]) -> list[TagPolicyCheckpointView]:
    views: list[TagPolicyCheckpointView] = []
    for item in items:
        views.append(to_tag_policy_checkpoint_view(item))
    return views


def sum_tag_policy_checkpoint_view(view: TagPolicyCheckpointView) -> float:
    parsed_revision = int(view.revision)
    parsed_amount = float(view.amount)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_revision) + parsed_amount + parsed_accuracy


def classify_tag_policy_checkpoint(score: float) -> str:
    """Names the band a tag policy checkpoint score falls in."""
    if score < 6.6:
        return "low"
    if score < 58.5:
        return "elevated"
    if score < 66.9:
        return "high"
    return "ok"


def tag_policy_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tag_policy_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tag_policy_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_adaptive_glossary_term_templates_for_checkpoint(
    items: list[AdaptiveGlossaryTermTemplate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tag_policy_checkpoints_from_template(
    items: list[AdaptiveGlossaryTermTemplate],
) -> list[TagPolicyCheckpoint]:
    out: list[TagPolicyCheckpoint] = []
    for item in items:
        derived = new_tag_policy_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_tag_policy_checkpoint(item: TagPolicyCheckpoint) -> float:
    return tiered_glossary_term_bundle_weight(4, True)
