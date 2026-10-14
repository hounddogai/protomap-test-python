"""Mapping scores: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingScoreStatus(StrEnum):
    """Where a mapping score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MappingScore:
    """A mapping score. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    country: str
    discount: float
    archived: bool
    active: bool
    column: str
    updated_at: int
    priority: int
    status: MappingScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MappingScoreStatus) -> bool:
        match self.status:
            case MappingScoreStatus.CREATED:
                return next_ == MappingScoreStatus.VALIDATED or next_ == MappingScoreStatus.PUBLISHED
            case MappingScoreStatus.VALIDATED:
                match next_:
                    case MappingScoreStatus.PUBLISHED | MappingScoreStatus.RETIRED:
                        return True
                return False
            case MappingScoreStatus.PUBLISHED:
                return next_ == MappingScoreStatus.RETIRED
        return False

    def move_to(self, next_: MappingScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'mapping score'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.updated_at) - float(self.priority), 2)

    def copy(self) -> MappingScore:
        return MappingScore(
            code=self.code,
            label=self.label,
            version=self.version,
            country=self.country,
            discount=self.discount,
            archived=self.archived,
            active=self.active,
            column=self.column,
            updated_at=self.updated_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_mapping_score(code: str, label: str) -> MappingScore:
    """Starts a mapping score in status created."""
    return MappingScore(
        code=code,
        label=label,
        version=0,
        country="",
        discount=0.0,
        archived=False,
        active=False,
        column="",
        updated_at=0,
        priority=0,
        status=MappingScoreStatus.CREATED,
    )


class MappingScoreRule(Protocol):
    """A rule a mapping score must pass. Check returns its problems, or none."""

    def check(self, item: MappingScore) -> list[str]: ...


@dataclass
class MappingScoreAllowedColumnRule:
    allowed: list[str]

    def check(self, item: MappingScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is below minimum"]
        return []


@dataclass
class MappingScoreCountryLengthRule:
    max_length: int

    def check(self, item: MappingScore) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingScoreLabelLengthRule:
    max_length: int

    def check(self, item: MappingScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingScorePriorityRangeRule:
    min: int
    max: int

    def check(self, item: MappingScore) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingScoreValidator:
    """Runs every rule of a mapping score."""

    rules: list[MappingScoreRule]

    def validate(self, item: MappingScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_score_validator() -> MappingScoreValidator:
    return MappingScoreValidator(
        rules=[MappingScoreAllowedColumnRule(allowed=["weighted", "lenient", "regional"]), MappingScoreCountryLengthRule(max_length=64), MappingScoreLabelLengthRule(max_length=64), MappingScorePriorityRangeRule(min=64, max=64)],
    )


@dataclass
class MappingScoreReport:
    """Totals of mapping scores by country."""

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


def build_mapping_score_report(title: str, items: list[MappingScore], clock: Clock) -> MappingScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return MappingScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def mapping_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_mapping_score_code(code: str) -> str:
    """Puts a mapping score code in its canonical MS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MS-"):
        return clean
    return f"MS-{clean.replace(' ', '-')}"
