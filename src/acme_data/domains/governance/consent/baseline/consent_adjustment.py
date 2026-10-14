"""Consent adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConsentAdjustmentStatus(StrEnum):
    """Where a consent adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentAdjustment:
    """One consent adjustment, with what the planners need to act on it."""

    code: str
    label: str
    category: str
    sample_rate: float
    column: str
    status: ConsentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentAdjustmentStatus) -> bool:
        match self.status:
            case ConsentAdjustmentStatus.DRAFT:
                match next_:
                    case ConsentAdjustmentStatus.PENDING:
                        return True
                return False
            case ConsentAdjustmentStatus.PENDING:
                return next_ == ConsentAdjustmentStatus.ACTIVE
            case ConsentAdjustmentStatus.ACTIVE:
                match next_:
                    case ConsentAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case ConsentAdjustmentStatus.SUSPENDED:
                match next_:
                    case ConsentAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consent adjustment'} {self.code}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> ConsentAdjustment:
        return ConsentAdjustment(
            code=self.code,
            label=self.label,
            category=self.category,
            sample_rate=self.sample_rate,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consent_adjustment(code: str, label: str) -> ConsentAdjustment:
    """Starts a consent adjustment in status draft."""
    return ConsentAdjustment(
        code=code,
        label=label,
        category="",
        sample_rate=0.0,
        column="",
        status=ConsentAdjustmentStatus.DRAFT,
    )


class ConsentAdjustmentRule(Protocol):
    """A rule a consent adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ConsentAdjustment) -> list[str]: ...


@dataclass
class ConsentAdjustmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ConsentAdjustment) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ConsentAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: ConsentAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentAdjustmentLabelLengthRule:
    max_length: int

    def check(self, item: ConsentAdjustment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentAdjustmentRequiredColumnRule:
    message: str

    def check(self, item: ConsentAdjustment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: ConsentAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ConsentAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentAdjustmentValidator:
    """Runs every rule of a consent adjustment."""

    rules: list[ConsentAdjustmentRule]

    def validate(self, item: ConsentAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_adjustment_validator() -> ConsentAdjustmentValidator:
    return ConsentAdjustmentValidator(
        rules=[ConsentAdjustmentSampleRateRangeRule(min=5.8, max=3804.6), ConsentAdjustmentRequiredCodeRule(message="consent adjustment needs this field"), ConsentAdjustmentLabelLengthRule(max_length=32), ConsentAdjustmentRequiredColumnRule(message="consent adjustment needs a value"), ConsentAdjustmentRequiredLabelRule(message="consent adjustment needs a value"), ConsentAdjustmentCodeLengthRule(max_length=3600)],
    )


class ConsentAdjustmentStep(Protocol):
    """One step of the consent adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentAdjustment, value: float) -> float: ...


@dataclass
class RoundingConsentAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryConsentAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ConsentAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsentAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConsentAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentAdjustmentEngine:
    """Runs the consent adjustment steps in order and keeps a trace of each."""

    steps: list[ConsentAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentAdjustment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ConsentAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_adjustment_engine() -> ConsentAdjustmentEngine:
    return ConsentAdjustmentEngine(
        steps=[RoundingConsentAdjustmentAdjuster(step=0.05), CategoryConsentAdjustmentAdjuster(factors={"north": 1.08, "central": 1.35, "west": 1.29}), CapConsentAdjustmentAdjuster(cap=45581.0), PercentConsentAdjustmentAdjuster(percent=-7.5)],
        trace=[],
        floor=2.8,
        ceiling=87884.6,
    )


@dataclass
class ConsentAdjustmentView:
    """How screens and exports show a consent adjustment."""

    code_text: str
    label_text: str
    category_text: str
    sample_rate: str
    column: str
    status_label: str


def to_consent_adjustment_view(item: ConsentAdjustment) -> ConsentAdjustmentView:
    return ConsentAdjustmentView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 120),
        category_text=item.category,
        sample_rate=format(item.sample_rate, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_consent_adjustment_views(items: list[ConsentAdjustment]) -> list[ConsentAdjustmentView]:
    views: list[ConsentAdjustmentView] = []
    for item in items:
        views.append(to_consent_adjustment_view(item))
    return views


def sum_consent_adjustment_view(view: ConsentAdjustmentView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


def consent_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_consent_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_consent_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_consent_adjustment_code(code: str) -> str:
    """Puts a consent adjustment code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"
