"""Tiered domain exceptions: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredDomainExceptionStatus(StrEnum):
    """Where a tiered domain exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredDomainException:
    """A tiered domain exception as the domain team keeps it."""

    code: str
    label: str
    source: str
    job_id: str
    score: float
    ratio: float
    freshness_hours: int
    status: TieredDomainExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDomainExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredDomainExceptionStatus) -> bool:
        match self.status:
            case TieredDomainExceptionStatus.PLANNED:
                match next_:
                    case TieredDomainExceptionStatus.CANCELLED:
                        return True
                return False
            case TieredDomainExceptionStatus.SCHEDULED:
                match next_:
                    case TieredDomainExceptionStatus.COMPLETED | TieredDomainExceptionStatus.CANCELLED:
                        return True
                return False
            case TieredDomainExceptionStatus.IN_PROGRESS:
                return next_ == TieredDomainExceptionStatus.COMPLETED
            case TieredDomainExceptionStatus.COMPLETED:
                return next_ == TieredDomainExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: TieredDomainExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered domain exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) * self.score, 2)

    def copy(self) -> TieredDomainException:
        return TieredDomainException(
            code=self.code,
            label=self.label,
            source=self.source,
            job_id=self.job_id,
            score=self.score,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_domain_exception(code: str, label: str) -> TieredDomainException:
    """Starts a tiered domain exception in status planned."""
    return TieredDomainException(
        code=code,
        label=label,
        source="",
        job_id="",
        score=0.0,
        ratio=0.0,
        freshness_hours=0,
        status=TieredDomainExceptionStatus.PLANNED,
    )


class TieredDomainExceptionRule(Protocol):
    """A rule a tiered domain exception must pass. Check returns its problems, or none."""

    def check(self, item: TieredDomainException) -> list[str]: ...


@dataclass
class TieredDomainExceptionRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredDomainException) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredDomainExceptionRequiredSourceRule:
    message: str

    def check(self, item: TieredDomainException) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDomainExceptionSourceLengthRule:
    max_length: int

    def check(self, item: TieredDomainException) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDomainExceptionValidator:
    """Runs every rule of a tiered domain exception."""

    rules: list[TieredDomainExceptionRule]

    def validate(self, item: TieredDomainException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDomainException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDomainException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_domain_exception_validator() -> TieredDomainExceptionValidator:
    return TieredDomainExceptionValidator(
        rules=[TieredDomainExceptionRatioRangeRule(min=3.6, max=4376.2), TieredDomainExceptionRequiredSourceRule(message="tiered domain exception needs a value"), TieredDomainExceptionSourceLengthRule(max_length=32)],
    )


class TieredDomainExceptionStep(Protocol):
    """One step of the tiered domain exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDomainException, value: float) -> float: ...


@dataclass
class RoundingTieredDomainExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredDomainException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredDomainExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredDomainException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceTieredDomainExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredDomainException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredDomainExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredDomainException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDomainExceptionFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: TieredDomainException, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredDomainExceptionEngine:
    """Runs the tiered domain exception steps in order and keeps a trace of each."""

    steps: list[TieredDomainExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredDomainException) -> float:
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

    def evaluate_all(self, items: list[TieredDomainException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_domain_exception_engine() -> TieredDomainExceptionEngine:
    return TieredDomainExceptionEngine(
        steps=[RoundingTieredDomainExceptionAdjuster(step=0.05), TieredTieredDomainExceptionAdjuster(bounds=[665.0, 3299.0, 4447.0, 9818.0], rates=[0.8, 1.03, 1.12, 1.05]), SourceTieredDomainExceptionAdjuster(factors={"south": 0.98}), MinimumTieredDomainExceptionAdjuster(minimum=0.5), TieredDomainExceptionFreshnessHoursOffsetAdjuster(weight=0.85)],
        trace=[],
        floor=2.9,
        ceiling=97960.7,
    )


@dataclass
class TieredDomainExceptionView:
    """How screens and exports show a tiered domain exception."""

    code: str
    label: str
    source: str
    job_id_text: str
    score: str
    ratio_text: str
    freshness_hours: str
    status_label: str


def to_tiered_domain_exception_view(item: TieredDomainException) -> TieredDomainExceptionView:
    return TieredDomainExceptionView(
        code=truncate(item.code, 80),
        label=item.label,
        source=item.source,
        job_id_text=item.job_id,
        score=format(item.score, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_domain_exception_views(items: list[TieredDomainException]) -> list[TieredDomainExceptionView]:
    views: list[TieredDomainExceptionView] = []
    for item in items:
        views.append(to_tiered_domain_exception_view(item))
    return views


def sum_tiered_domain_exception_view(view: TieredDomainExceptionView) -> float:
    parsed_score = float(view.score)
    parsed_ratio = float(view.ratio_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_score + parsed_ratio + float(parsed_freshness_hours)


def merge_tiered_domain_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_domain_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34656.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34656.0:
            break
        spent += amount
        accepted += 1
    return accepted
