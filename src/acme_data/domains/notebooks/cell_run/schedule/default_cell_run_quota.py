"""Default cell run quotas: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultCellRunQuotaStatus(StrEnum):
    """Where a default cell run quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultCellRunQuota:
    """A default cell run quota as the cell run team keeps it."""

    code: str
    label: str
    null_ratio: float
    description: str
    category: str
    segment: str
    status: DefaultCellRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCellRunQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultCellRunQuotaStatus) -> bool:
        match self.status:
            case DefaultCellRunQuotaStatus.REQUESTED:
                match next_:
                    case DefaultCellRunQuotaStatus.EXPIRED:
                        return True
                return False
            case DefaultCellRunQuotaStatus.GRANTED:
                return next_ == DefaultCellRunQuotaStatus.REVOKED
            case DefaultCellRunQuotaStatus.REVOKED:
                match next_:
                    case DefaultCellRunQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCellRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cell run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default cell run quota'} {self.code}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> DefaultCellRunQuota:
        return DefaultCellRunQuota(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            description=self.description,
            category=self.category,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_cell_run_quota(code: str, label: str) -> DefaultCellRunQuota:
    """Starts a default cell run quota in status requested."""
    return DefaultCellRunQuota(
        code=code,
        label=label,
        null_ratio=0.0,
        description="",
        category="",
        segment="",
        status=DefaultCellRunQuotaStatus.REQUESTED,
    )


class DefaultCellRunQuotaRule(Protocol):
    """A rule a default cell run quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCellRunQuota) -> list[str]: ...


@dataclass
class DefaultCellRunQuotaNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultCellRunQuota) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCellRunQuotaRequiredCodeRule:
    message: str

    def check(self, item: DefaultCellRunQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunQuotaRequiredDescriptionRule:
    message: str

    def check(self, item: DefaultCellRunQuota) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunQuotaValidator:
    """Runs every rule of a default cell run quota."""

    rules: list[DefaultCellRunQuotaRule]

    def validate(self, item: DefaultCellRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCellRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCellRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cell_run_quota_validator() -> DefaultCellRunQuotaValidator:
    return DefaultCellRunQuotaValidator(
        rules=[DefaultCellRunQuotaNullRatioRangeRule(min=7.4, max=1945.5), DefaultCellRunQuotaRequiredCodeRule(message="default cell run quota needs a value"), DefaultCellRunQuotaRequiredDescriptionRule(message="default cell run quota needs a value")],
    )


class DefaultCellRunQuotaStep(Protocol):
    """One step of the default cell run quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCellRunQuota, value: float) -> float: ...


@dataclass
class MinimumDefaultCellRunQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCellRunQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultCellRunQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCellRunQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultCellRunQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCellRunQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCellRunQuotaEngine:
    """Runs the default cell run quota steps in order and keeps a trace of each."""

    steps: list[DefaultCellRunQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultCellRunQuota) -> float:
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

    def evaluate_all(self, items: list[DefaultCellRunQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_cell_run_quota_engine(flags: Registry) -> DefaultCellRunQuotaEngine:
    return DefaultCellRunQuotaEngine(
        steps=[MinimumDefaultCellRunQuotaAdjuster(minimum=6.7), RoundingDefaultCellRunQuotaAdjuster(step=0.1), FlaggedDefaultCellRunQuotaAdjuster(flags=flags, flag="default-cell-run-quota-adaptive", percent=-4.0)],
        trace=[],
        floor=0.9,
        ceiling=24501.2,
    )


@dataclass
class DefaultCellRunQuotaView:
    """How screens and exports show a default cell run quota."""

    code_text: str
    label: str
    null_ratio: str
    description: str
    category: str
    segment_text: str
    status_label: str


def to_default_cell_run_quota_view(item: DefaultCellRunQuota) -> DefaultCellRunQuotaView:
    return DefaultCellRunQuotaView(
        code_text=item.code,
        label=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        description=truncate(item.description, 80),
        category=item.category,
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_default_cell_run_quota_views(items: list[DefaultCellRunQuota]) -> list[DefaultCellRunQuotaView]:
    views: list[DefaultCellRunQuotaView] = []
    for item in items:
        views.append(to_default_cell_run_quota_view(item))
    return views


def sum_default_cell_run_quota_view(view: DefaultCellRunQuotaView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


def default_cell_run_quota_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def default_cell_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50327.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50327.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_cell_run_quota(score: float) -> str:
    """Names the band a default cell run quota score falls in."""
    if score < 39.2:
        return "minimal"
    if score < 45.8:
        return "ok"
    return "watch"


def normalize_default_cell_run_quota_code(code: str) -> str:
    """Puts a default cell run quota code in its canonical DCRQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCRQ-"):
        return clean
    return f"DCRQ-{clean.replace(' ', '-')}"
