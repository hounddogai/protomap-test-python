"""Adaptive glossary term targets: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveGlossaryTermTargetStatus(StrEnum):
    """Where a adaptive glossary term target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveGlossaryTermTarget:
    """A adaptive glossary term target. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    locale: str
    retries: int
    country: str
    rate: float
    discount: float
    margin: float
    column: str
    status: AdaptiveGlossaryTermTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGlossaryTermTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGlossaryTermTargetStatus) -> bool:
        match self.status:
            case AdaptiveGlossaryTermTargetStatus.OPEN:
                match next_:
                    case AdaptiveGlossaryTermTargetStatus.IN_REVIEW:
                        return True
                return False
            case AdaptiveGlossaryTermTargetStatus.IN_REVIEW:
                return next_ == AdaptiveGlossaryTermTargetStatus.RESOLVED or next_ == AdaptiveGlossaryTermTargetStatus.ARCHIVED
            case AdaptiveGlossaryTermTargetStatus.RESOLVED:
                return next_ == AdaptiveGlossaryTermTargetStatus.ARCHIVED
            case AdaptiveGlossaryTermTargetStatus.REOPENED:
                match next_:
                    case AdaptiveGlossaryTermTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveGlossaryTermTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive glossary term target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(self.rate * self.discount, 2)

    def copy(self) -> AdaptiveGlossaryTermTarget:
        return AdaptiveGlossaryTermTarget(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            locale=self.locale,
            retries=self.retries,
            country=self.country,
            rate=self.rate,
            discount=self.discount,
            margin=self.margin,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_glossary_term_target(code: str, name: str) -> AdaptiveGlossaryTermTarget:
    """Starts a adaptive glossary term target in status open."""
    return AdaptiveGlossaryTermTarget(
        code=code,
        name=name,
        created_at=0,
        locale="",
        retries=0,
        country="",
        rate=0.0,
        discount=0.0,
        margin=0.0,
        column="",
        status=AdaptiveGlossaryTermTargetStatus.OPEN,
    )


class AdaptiveGlossaryTermTargetRule(Protocol):
    """A rule a adaptive glossary term target must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGlossaryTermTarget) -> list[str]: ...


@dataclass
class AdaptiveGlossaryTermTargetCountryLengthRule:
    max_length: int

    def check(self, item: AdaptiveGlossaryTermTarget) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGlossaryTermTargetRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveGlossaryTermTarget) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveGlossaryTermTargetRequiredNameRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermTargetNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveGlossaryTermTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGlossaryTermTargetValidator:
    """Runs every rule of a adaptive glossary term target."""

    rules: list[AdaptiveGlossaryTermTargetRule]

    def validate(self, item: AdaptiveGlossaryTermTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveGlossaryTermTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGlossaryTermTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_glossary_term_target_validator() -> AdaptiveGlossaryTermTargetValidator:
    return AdaptiveGlossaryTermTargetValidator(
        rules=[AdaptiveGlossaryTermTargetCountryLengthRule(max_length=64), AdaptiveGlossaryTermTargetRateRangeRule(min=6.6, max=1411.4), AdaptiveGlossaryTermTargetRequiredNameRule(message="adaptive glossary term target needs an entry"), AdaptiveGlossaryTermTargetNameLengthRule(max_length=255)],
    )


class AdaptiveGlossaryTermTargetStep(Protocol):
    """One step of the adaptive glossary term target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveGlossaryTermTarget, value: float) -> float: ...


@dataclass
class TieredAdaptiveGlossaryTermTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveGlossaryTermTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveGlossaryTermTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveGlossaryTermTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveGlossaryTermTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveGlossaryTermTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleAdaptiveGlossaryTermTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: AdaptiveGlossaryTermTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveGlossaryTermTargetCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: AdaptiveGlossaryTermTarget, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingAdaptiveGlossaryTermTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveGlossaryTermTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveGlossaryTermTargetEngine:
    """Runs the adaptive glossary term target steps in order and keeps a trace of each."""

    steps: list[AdaptiveGlossaryTermTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveGlossaryTermTarget) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[AdaptiveGlossaryTermTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_glossary_term_target_engine() -> AdaptiveGlossaryTermTargetEngine:
    return AdaptiveGlossaryTermTargetEngine(
        steps=[TieredAdaptiveGlossaryTermTargetAdjuster(bounds=[165.0, 4831.0, 6462.0], rates=[0.83, 1.1, 0.81]), CapAdaptiveGlossaryTermTargetAdjuster(cap=30214.0), PercentAdaptiveGlossaryTermTargetAdjuster(percent=7.8), LocaleAdaptiveGlossaryTermTargetAdjuster(factors={"retail": 1.37, "north": 1.13}), AdaptiveGlossaryTermTargetCreatedAtOffsetAdjuster(weight=0.11), RoundingAdaptiveGlossaryTermTargetAdjuster(step=0.5)],
        trace=[],
        floor=1.3,
        ceiling=66746.1,
    )


@dataclass
class AdaptiveGlossaryTermTargetReport:
    """Totals of adaptive glossary term targets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_adaptive_glossary_term_target_report(
    title: str,
    items: list[AdaptiveGlossaryTermTarget],
    clock: Clock,
) -> AdaptiveGlossaryTermTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveGlossaryTermTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_adaptive_glossary_term_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-glossary-term-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_glossary_term_target_code(code: str) -> str:
    """Puts a adaptive glossary term target code in its canonical AGTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGTT-"):
        return clean
    return f"AGTT-{clean.replace(' ', '-')}"
