"""Lenient glossary term targets: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.preference.tag_policy_preference import (
    TagPolicyPreference,
    normalize_tag_policy_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientGlossaryTermTargetStatus(StrEnum):
    """Where a lenient glossary term target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientGlossaryTermTarget:
    """A lenient glossary term target. Its code is unique within a tenant."""

    code: str
    name: str
    duration_minutes: int
    notes: str
    country: str
    reviewer: str
    description: str
    region: str
    version: int
    retries: int
    starts_at: int
    status: LenientGlossaryTermTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGlossaryTermTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientGlossaryTermTargetStatus) -> bool:
        match self.status:
            case LenientGlossaryTermTargetStatus.PLANNED:
                match next_:
                    case LenientGlossaryTermTargetStatus.COMPLETED | LenientGlossaryTermTargetStatus.CANCELLED:
                        return True
                return False
            case LenientGlossaryTermTargetStatus.SCHEDULED:
                match next_:
                    case LenientGlossaryTermTargetStatus.IN_PROGRESS | LenientGlossaryTermTargetStatus.COMPLETED:
                        return True
                return False
            case LenientGlossaryTermTargetStatus.IN_PROGRESS:
                return next_ == LenientGlossaryTermTargetStatus.COMPLETED or next_ == LenientGlossaryTermTargetStatus.CANCELLED
            case LenientGlossaryTermTargetStatus.COMPLETED:
                match next_:
                    case LenientGlossaryTermTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGlossaryTermTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient glossary term target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(float(self.retries) + float(self.version), 2)

    def copy(self) -> LenientGlossaryTermTarget:
        return LenientGlossaryTermTarget(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            country=self.country,
            reviewer=self.reviewer,
            description=self.description,
            region=self.region,
            version=self.version,
            retries=self.retries,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_glossary_term_target(code: str, name: str) -> LenientGlossaryTermTarget:
    """Starts a lenient glossary term target in status planned."""
    return LenientGlossaryTermTarget(
        code=code,
        name=name,
        duration_minutes=0,
        notes="",
        country="",
        reviewer="",
        description="",
        region="",
        version=0,
        retries=0,
        starts_at=0,
        status=LenientGlossaryTermTargetStatus.PLANNED,
    )


class LenientGlossaryTermTargetRule(Protocol):
    """A rule a lenient glossary term target must pass. Check returns its problems, or none."""

    def check(self, item: LenientGlossaryTermTarget) -> list[str]: ...


@dataclass
class LenientGlossaryTermTargetRequiredCountryRule:
    message: str

    def check(self, item: LenientGlossaryTermTarget) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGlossaryTermTargetCountryLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermTarget) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermTargetStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientGlossaryTermTarget) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LenientGlossaryTermTargetDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientGlossaryTermTarget) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class LenientGlossaryTermTargetRequiredCodeRule:
    message: str

    def check(self, item: LenientGlossaryTermTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGlossaryTermTargetValidator:
    """Runs every rule of a lenient glossary term target."""

    rules: list[LenientGlossaryTermTargetRule]

    def validate(self, item: LenientGlossaryTermTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGlossaryTermTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGlossaryTermTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_glossary_term_target_validator() -> LenientGlossaryTermTargetValidator:
    return LenientGlossaryTermTargetValidator(
        rules=[LenientGlossaryTermTargetRequiredCountryRule(message="lenient glossary term target needs a value"), LenientGlossaryTermTargetCountryLengthRule(max_length=255), LenientGlossaryTermTargetStartsAtRangeRule(min=80, max=3600), LenientGlossaryTermTargetDurationMinutesRangeRule(min=120, max=3600), LenientGlossaryTermTargetRequiredCodeRule(message="lenient glossary term target needs an entry")],
    )


class LenientGlossaryTermTargetAdjuster(Protocol):
    """One step of the lenient glossary term target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGlossaryTermTarget, value: float) -> float: ...


@dataclass
class CountryLenientGlossaryTermTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LenientGlossaryTermTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientGlossaryTermTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientGlossaryTermTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientGlossaryTermTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientGlossaryTermTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientGlossaryTermTargetEngine:
    """Runs the lenient glossary term target steps in order and keeps a trace of each."""

    steps: list[LenientGlossaryTermTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientGlossaryTermTarget) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LenientGlossaryTermTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_glossary_term_target_engine() -> LenientGlossaryTermTargetEngine:
    return LenientGlossaryTermTargetEngine(
        steps=[CountryLenientGlossaryTermTargetAdjuster(factors={"north": 1.18, "south": 1.01, "west": 1.2}), RoundingLenientGlossaryTermTargetAdjuster(step=0.5), MinimumLenientGlossaryTermTargetAdjuster(minimum=13.7)],
        trace=[],
        floor=3.3,
        ceiling=80710.3,
    )


@dataclass
class LenientGlossaryTermTargetReport:
    """Totals of lenient glossary term targets by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_lenient_glossary_term_target_report(
    title: str,
    items: list[LenientGlossaryTermTarget],
    clock: Clock,
) -> LenientGlossaryTermTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientGlossaryTermTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_glossary_term_target_code(code: str) -> str:
    """Puts a lenient glossary term target code in its canonical LGTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGTT-"):
        return clean
    return f"LGTT-{clean.replace(' ', '-')}"


def lenient_glossary_term_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_lenient_glossary_term_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-glossary-term-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tag_policy_preferences_for_target(items: list[TagPolicyPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_lenient_glossary_term_targets_from_preference(
    items: list[TagPolicyPreference],
) -> list[LenientGlossaryTermTarget]:
    out: list[LenientGlossaryTermTarget] = []
    for item in items:
        derived = new_lenient_glossary_term_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_lenient_glossary_term_target(item: LenientGlossaryTermTarget) -> str:
    return normalize_tag_policy_preference_code(item.code)
