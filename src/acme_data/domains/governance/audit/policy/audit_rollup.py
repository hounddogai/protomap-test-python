"""Audit rollups: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.cycle.masking_rule_claim import masking_rule_claim_weight
from acme_data.domains.governance.masking_rule.cycle.masking_rule_review import MaskingRuleReview
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AuditRollupStatus(StrEnum):
    """Where a audit rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AuditRollup:
    """A audit rollup as the audit team keeps it."""

    code: str
    label: str
    schema_version: int
    score: float
    batch_size: int
    minimum: float
    quantity: int
    name: str
    margin: float
    status: AuditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AuditRollupStatus) -> bool:
        match self.status:
            case AuditRollupStatus.CREATED:
                return next_ == AuditRollupStatus.PUBLISHED
            case AuditRollupStatus.VALIDATED:
                match next_:
                    case AuditRollupStatus.PUBLISHED | AuditRollupStatus.RETIRED:
                        return True
                return False
            case AuditRollupStatus.PUBLISHED:
                return next_ == AuditRollupStatus.RETIRED
        return False

    def move_to(self, next_: AuditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'audit rollup'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.quantity) + self.margin, 2)

    def copy(self) -> AuditRollup:
        return AuditRollup(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            score=self.score,
            batch_size=self.batch_size,
            minimum=self.minimum,
            quantity=self.quantity,
            name=self.name,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_audit_rollup(code: str, label: str) -> AuditRollup:
    """Starts a audit rollup in status created."""
    return AuditRollup(
        code=code,
        label=label,
        schema_version=0,
        score=0.0,
        batch_size=0,
        minimum=0.0,
        quantity=0,
        name="",
        margin=0.0,
        status=AuditRollupStatus.CREATED,
    )


class AuditRollupRule(Protocol):
    """A rule a audit rollup must pass. Check returns its problems, or none."""

    def check(self, item: AuditRollup) -> list[str]: ...


@dataclass
class AuditRollupLabelLengthRule:
    max_length: int

    def check(self, item: AuditRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditRollupAllowedNameRule:
    allowed: list[str]

    def check(self, item: AuditRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class AuditRollupBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AuditRollup) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditRollupScoreRangeRule:
    min: float
    max: float

    def check(self, item: AuditRollup) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class AuditRollupMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AuditRollup) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class AuditRollupRequiredCodeRule:
    message: str

    def check(self, item: AuditRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditRollupValidator:
    """Runs every rule of a audit rollup."""

    rules: list[AuditRollupRule]

    def validate(self, item: AuditRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_rollup_validator() -> AuditRollupValidator:
    return AuditRollupValidator(
        rules=[AuditRollupLabelLengthRule(max_length=86400), AuditRollupAllowedNameRule(allowed=[]), AuditRollupBatchSizeRangeRule(min=120, max=86400), AuditRollupScoreRangeRule(min=1.0, max=2435.2), AuditRollupMinimumRangeRule(min=5.0, max=4450.6), AuditRollupRequiredCodeRule(message="audit rollup needs this field")],
    )


class AuditRollupStep(Protocol):
    """One step of the audit rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditRollup, value: float) -> float: ...


@dataclass
class TieredAuditRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAuditRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelAuditRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AuditRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AuditRollupEngine:
    """Runs the audit rollup steps in order and keeps a trace of each."""

    steps: list[AuditRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AuditRollup) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[AuditRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_audit_rollup_engine() -> AuditRollupEngine:
    return AuditRollupEngine(
        steps=[TieredAuditRollupAdjuster(bounds=[2894.0, 4836.0], rates=[0.86, 1.03]), RoundingAuditRollupAdjuster(step=0.5), LabelAuditRollupAdjuster(factors={"east": 1.22})],
        trace=[],
        floor=1.0,
        ceiling=86976.4,
    )


@dataclass
class AuditRollupView:
    """How screens and exports show a audit rollup."""

    code: str
    label: str
    schema_version: str
    score: str
    batch_size: str
    minimum: str
    quantity: str
    name_text: str
    margin: str
    status_label: str


def to_audit_rollup_view(item: AuditRollup) -> AuditRollupView:
    return AuditRollupView(
        code=item.code,
        label=item.label,
        schema_version=str(item.schema_version),
        score=format(item.score, ".2f"),
        batch_size=str(item.batch_size),
        minimum=format(item.minimum, ".2f"),
        quantity=str(item.quantity),
        name_text=item.name,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_audit_rollup_views(items: list[AuditRollup]) -> list[AuditRollupView]:
    views: list[AuditRollupView] = []
    for item in items:
        views.append(to_audit_rollup_view(item))
    return views


def sum_audit_rollup_view(view: AuditRollupView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_score = float(view.score)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_schema_version) + parsed_score + float(parsed_batch_size)


def classify_audit_rollup(score: float) -> str:
    """Names the band a audit rollup score falls in."""
    if score < 8.6:
        return "low"
    if score < 53.5:
        return "minimal"
    if score < 64.0:
        return "critical"
    return "watch"


def normalize_audit_rollup_code(code: str) -> str:
    """Puts a audit rollup code in its canonical AR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AR-"):
        return clean
    return f"AR-{clean.replace(' ', '-')}"


def summarize_masking_rule_reviews_for_rollup(items: list[MaskingRuleReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_audit_rollups_from_review(items: list[MaskingRuleReview]) -> list[AuditRollup]:
    out: list[AuditRollup] = []
    for item in items:
        derived = new_audit_rollup(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_audit_rollup(item: AuditRollup) -> float:
    return masking_rule_claim_weight(9, True)
