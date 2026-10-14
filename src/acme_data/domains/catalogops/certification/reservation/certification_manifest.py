"""Certification manifests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CertificationManifestStatus(StrEnum):
    """Where a certification manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationManifest:
    """A certification manifest. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    phone: str
    window_days: int
    budget: float
    ratio: float
    column: str
    status: CertificationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationManifestStatus) -> bool:
        match self.status:
            case CertificationManifestStatus.OPEN:
                return next_ == CertificationManifestStatus.IN_REVIEW
            case CertificationManifestStatus.IN_REVIEW:
                match next_:
                    case CertificationManifestStatus.REOPENED:
                        return True
                return False
            case CertificationManifestStatus.RESOLVED:
                return next_ == CertificationManifestStatus.REOPENED or next_ == CertificationManifestStatus.ARCHIVED
            case CertificationManifestStatus.REOPENED:
                return next_ == CertificationManifestStatus.ARCHIVED
        return False

    def move_to(self, next_: CertificationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'certification manifest'} {self.code}"

    def effective_value(self) -> float:
        return round(self.minimum * self.ratio, 2)

    def copy(self) -> CertificationManifest:
        return CertificationManifest(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            phone=self.phone,
            window_days=self.window_days,
            budget=self.budget,
            ratio=self.ratio,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_manifest(code: str, name: str) -> CertificationManifest:
    """Starts a certification manifest in status open."""
    return CertificationManifest(
        code=code,
        name=name,
        minimum=0.0,
        phone="",
        window_days=0,
        budget=0.0,
        ratio=0.0,
        column="",
        status=CertificationManifestStatus.OPEN,
    )


class CertificationManifestRule(Protocol):
    """A rule a certification manifest must pass. Check returns its problems, or none."""

    def check(self, item: CertificationManifest) -> list[str]: ...


@dataclass
class CertificationManifestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CertificationManifest) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class CertificationManifestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CertificationManifest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationManifestNameLengthRule:
    max_length: int

    def check(self, item: CertificationManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationManifestCodeLengthRule:
    max_length: int

    def check(self, item: CertificationManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationManifestCodePrefixRule:
    prefix: str

    def check(self, item: CertificationManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationManifestRequiredNameRule:
    message: str

    def check(self, item: CertificationManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationManifestValidator:
    """Runs every rule of a certification manifest."""

    rules: list[CertificationManifestRule]

    def validate(self, item: CertificationManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_manifest_validator() -> CertificationManifestValidator:
    return CertificationManifestValidator(
        rules=[CertificationManifestBudgetRangeRule(min=1.6, max=3691.5), CertificationManifestMinimumRangeRule(min=6.6, max=2172.7), CertificationManifestNameLengthRule(max_length=3600), CertificationManifestCodeLengthRule(max_length=80), CertificationManifestCodePrefixRule(prefix="OPS"), CertificationManifestRequiredNameRule(message="certification manifest needs a value")],
    )


class CertificationManifestModifier(Protocol):
    """One step of the certification manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationManifest, value: float) -> float: ...


@dataclass
class RoundingCertificationManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameCertificationManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CertificationManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCertificationManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationManifestEngine:
    """Runs the certification manifest steps in order and keeps a trace of each."""

    steps: list[CertificationManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationManifest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_manifest_engine() -> CertificationManifestEngine:
    return CertificationManifestEngine(
        steps=[RoundingCertificationManifestAdjuster(step=0.05), NameCertificationManifestAdjuster(factors={"central": 1.28, "south": 1.29, "north": 1.3}), PercentCertificationManifestAdjuster(percent=8.6)],
        trace=[],
        floor=4.6,
        ceiling=37462.0,
    )


@dataclass
class CertificationManifestView:
    """How screens and exports show a certification manifest."""

    code: str
    name: str
    minimum: str
    phone: str
    window_days: str
    budget: str
    ratio: str
    column_text: str
    status_label: str


def to_certification_manifest_view(item: CertificationManifest) -> CertificationManifestView:
    return CertificationManifestView(
        code=item.code,
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        phone=item.phone,
        window_days=str(item.window_days),
        budget=format(item.budget, ".2f"),
        ratio=format(item.ratio, ".2f"),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_certification_manifest_views(items: list[CertificationManifest]) -> list[CertificationManifestView]:
    views: list[CertificationManifestView] = []
    for item in items:
        views.append(to_certification_manifest_view(item))
    return views


def sum_certification_manifest_view(view: CertificationManifestView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_window_days = int(view.window_days)
    parsed_budget = float(view.budget)
    return parsed_minimum + float(parsed_window_days) + parsed_budget


def certification_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29556.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29556.0:
            break
        spent += amount
        accepted += 1
    return accepted


def certification_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
