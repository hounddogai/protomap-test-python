"""Adaptive glossary term scores: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveGlossaryTermScoreStatus(StrEnum):
    """Where a adaptive glossary term score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveGlossaryTermScore:
    """A adaptive glossary term score. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    notes: str
    contact_email: str
    phone: str
    attributes: dict[str, str]
    quantity: int
    status: AdaptiveGlossaryTermScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGlossaryTermScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGlossaryTermScoreStatus) -> bool:
        match self.status:
            case AdaptiveGlossaryTermScoreStatus.IDLE:
                return next_ == AdaptiveGlossaryTermScoreStatus.WARMING or next_ == AdaptiveGlossaryTermScoreStatus.READY
            case AdaptiveGlossaryTermScoreStatus.WARMING:
                return next_ == AdaptiveGlossaryTermScoreStatus.READY or next_ == AdaptiveGlossaryTermScoreStatus.DRAINING
            case AdaptiveGlossaryTermScoreStatus.READY:
                match next_:
                    case AdaptiveGlossaryTermScoreStatus.STOPPED:
                        return True
                return False
            case AdaptiveGlossaryTermScoreStatus.DRAINING:
                return next_ == AdaptiveGlossaryTermScoreStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveGlossaryTermScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive glossary term score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveGlossaryTermScore:
        return AdaptiveGlossaryTermScore(
            code=self.code,
            title=self.title,
            column=self.column,
            notes=self.notes,
            contact_email=self.contact_email,
            phone=self.phone,
            attributes=self.attributes,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_glossary_term_score(code: str, title: str) -> AdaptiveGlossaryTermScore:
    """Starts a adaptive glossary term score in status idle."""
    return AdaptiveGlossaryTermScore(
        code=code,
        title=title,
        column="",
        notes="",
        contact_email="",
        phone="",
        attributes={},
        quantity=0,
        status=AdaptiveGlossaryTermScoreStatus.IDLE,
    )


class AdaptiveGlossaryTermScoreRule(Protocol):
    """A rule a adaptive glossary term score must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGlossaryTermScore) -> list[str]: ...


@dataclass
class AdaptiveGlossaryTermScoreAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveGlossaryTermScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class AdaptiveGlossaryTermScoreTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveGlossaryTermScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGlossaryTermScoreCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveGlossaryTermScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveGlossaryTermScoreNotesLengthRule:
    max_length: int

    def check(self, item: AdaptiveGlossaryTermScore) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGlossaryTermScoreRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermScoreValidator:
    """Runs every rule of a adaptive glossary term score."""

    rules: list[AdaptiveGlossaryTermScoreRule]

    def validate(self, item: AdaptiveGlossaryTermScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveGlossaryTermScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGlossaryTermScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_glossary_term_score_validator() -> AdaptiveGlossaryTermScoreValidator:
    return AdaptiveGlossaryTermScoreValidator(
        rules=[AdaptiveGlossaryTermScoreAllowedTitleRule(allowed=["default", "default", "adaptive"]), AdaptiveGlossaryTermScoreTitleLengthRule(max_length=64), AdaptiveGlossaryTermScoreCodePrefixRule(prefix="REF"), AdaptiveGlossaryTermScoreNotesLengthRule(max_length=255), AdaptiveGlossaryTermScoreRequiredCodeRule(message="adaptive glossary term score needs this field")],
    )


class AdaptiveGlossaryTermScoreFactor(Protocol):
    """One step of the adaptive glossary term score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveGlossaryTermScore, value: float) -> float: ...


@dataclass
class TieredAdaptiveGlossaryTermScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveGlossaryTermScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveGlossaryTermScoreQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: AdaptiveGlossaryTermScore, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TitleAdaptiveGlossaryTermScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveGlossaryTermScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveGlossaryTermScoreEngine:
    """Runs the adaptive glossary term score steps in order and keeps a trace of each."""

    steps: list[AdaptiveGlossaryTermScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveGlossaryTermScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveGlossaryTermScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_glossary_term_score_engine() -> AdaptiveGlossaryTermScoreEngine:
    return AdaptiveGlossaryTermScoreEngine(
        steps=[TieredAdaptiveGlossaryTermScoreAdjuster(bounds=[709.0, 4807.0], rates=[0.92, 0.83]), AdaptiveGlossaryTermScoreQuantityOffsetAdjuster(weight=1.81), TitleAdaptiveGlossaryTermScoreAdjuster(factors={"online": 1.29, "east": 0.85})],
        trace=[],
        floor=0.0,
        ceiling=65329.2,
    )


@dataclass
class AdaptiveGlossaryTermScoreReport:
    """Totals of adaptive glossary term scores by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_glossary_term_score_report(
    title: str,
    items: list[AdaptiveGlossaryTermScore],
    clock: Clock,
) -> AdaptiveGlossaryTermScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveGlossaryTermScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_glossary_term_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_glossary_term_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56019.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56019.0:
            break
        spent += amount
        accepted += 1
    return accepted
