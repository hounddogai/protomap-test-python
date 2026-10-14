"""Legacy feature view targets: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyFeatureViewTargetStatus(StrEnum):
    """Where a legacy feature view target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyFeatureViewTarget:
    """The record of a legacy feature view target and its current status."""

    code: str
    label: str
    sequence: int
    amount: float
    name: str
    tags: list[str]
    ratio: float
    status: LegacyFeatureViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewTargetStatus) -> bool:
        match self.status:
            case LegacyFeatureViewTargetStatus.CREATED:
                match next_:
                    case LegacyFeatureViewTargetStatus.VALIDATED | LegacyFeatureViewTargetStatus.RETIRED:
                        return True
                return False
            case LegacyFeatureViewTargetStatus.VALIDATED:
                match next_:
                    case LegacyFeatureViewTargetStatus.PUBLISHED:
                        return True
                return False
            case LegacyFeatureViewTargetStatus.PUBLISHED:
                return next_ == LegacyFeatureViewTargetStatus.RETIRED
        return False

    def move_to(self, next_: LegacyFeatureViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy feature view target'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.sequence) * self.amount, 2)

    def copy(self) -> LegacyFeatureViewTarget:
        return LegacyFeatureViewTarget(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            amount=self.amount,
            name=self.name,
            tags=self.tags,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_feature_view_target(code: str, label: str) -> LegacyFeatureViewTarget:
    """Starts a legacy feature view target in status created."""
    return LegacyFeatureViewTarget(
        code=code,
        label=label,
        sequence=0,
        amount=0.0,
        name="",
        tags=[],
        ratio=0.0,
        status=LegacyFeatureViewTargetStatus.CREATED,
    )


class LegacyFeatureViewTargetRule(Protocol):
    """A rule a legacy feature view target must pass. Check returns its problems, or none."""

    def check(self, item: LegacyFeatureViewTarget) -> list[str]: ...


@dataclass
class LegacyFeatureViewTargetRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyFeatureViewTarget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class LegacyFeatureViewTargetLabelLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewTargetCodeLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewTargetRequiredNameRule:
    message: str

    def check(self, item: LegacyFeatureViewTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyFeatureViewTargetValidator:
    """Runs every rule of a legacy feature view target."""

    rules: list[LegacyFeatureViewTargetRule]

    def validate(self, item: LegacyFeatureViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyFeatureViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyFeatureViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_feature_view_target_validator() -> LegacyFeatureViewTargetValidator:
    return LegacyFeatureViewTargetValidator(
        rules=[LegacyFeatureViewTargetRatioRangeRule(min=8.8, max=421.5), LegacyFeatureViewTargetLabelLengthRule(max_length=3600), LegacyFeatureViewTargetCodeLengthRule(max_length=80), LegacyFeatureViewTargetRequiredNameRule(message="legacy feature view target needs an entry")],
    )


@dataclass
class LegacyFeatureViewTargetReport:
    """Totals of legacy feature view targets by label."""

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


def build_legacy_feature_view_target_report(
    title: str,
    items: list[LegacyFeatureViewTarget],
    clock: Clock,
) -> LegacyFeatureViewTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyFeatureViewTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_feature_view_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-feature-view-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_feature_view_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_feature_view_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
