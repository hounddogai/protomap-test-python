"""Weighted parameter entries: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_baseline.strict_notebook_baseline import (
    StrictNotebookBaseline,
    strict_notebook_baseline_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedParameterEntryStatus(StrEnum):
    """Where a weighted parameter entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedParameterEntry:
    """The record of a weighted parameter entry and its current status."""

    code: str
    title: str
    attributes: dict[str, str]
    checksum: str
    timezone: str
    minimum: float
    model_id: str
    grace_days: int
    score: float
    external_ref: str
    status: WeightedParameterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedParameterEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedParameterEntryStatus) -> bool:
        match self.status:
            case WeightedParameterEntryStatus.CREATED:
                match next_:
                    case WeightedParameterEntryStatus.VALIDATED | WeightedParameterEntryStatus.RETIRED:
                        return True
                return False
            case WeightedParameterEntryStatus.VALIDATED:
                return next_ == WeightedParameterEntryStatus.PUBLISHED
            case WeightedParameterEntryStatus.PUBLISHED:
                return next_ == WeightedParameterEntryStatus.RETIRED
        return False

    def move_to(self, next_: WeightedParameterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted parameter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.minimum + float(self.grace_days), 2)

    def copy(self) -> WeightedParameterEntry:
        return WeightedParameterEntry(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            checksum=self.checksum,
            timezone=self.timezone,
            minimum=self.minimum,
            model_id=self.model_id,
            grace_days=self.grace_days,
            score=self.score,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_parameter_entry(code: str, title: str) -> WeightedParameterEntry:
    """Starts a weighted parameter entry in status created."""
    return WeightedParameterEntry(
        code=code,
        title=title,
        attributes={},
        checksum="",
        timezone="",
        minimum=0.0,
        model_id="",
        grace_days=0,
        score=0.0,
        external_ref="",
        status=WeightedParameterEntryStatus.CREATED,
    )


class WeightedParameterEntryRule(Protocol):
    """A rule a weighted parameter entry must pass. Check returns its problems, or none."""

    def check(self, item: WeightedParameterEntry) -> list[str]: ...


@dataclass
class WeightedParameterEntryChecksumLengthRule:
    max_length: int

    def check(self, item: WeightedParameterEntry) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedParameterEntryTimezoneLengthRule:
    max_length: int

    def check(self, item: WeightedParameterEntry) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedParameterEntryCodeLengthRule:
    max_length: int

    def check(self, item: WeightedParameterEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedParameterEntryRequiredTitleRule:
    message: str

    def check(self, item: WeightedParameterEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedParameterEntryScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedParameterEntry) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedParameterEntryMinimumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedParameterEntry) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedParameterEntryValidator:
    """Runs every rule of a weighted parameter entry."""

    rules: list[WeightedParameterEntryRule]

    def validate(self, item: WeightedParameterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedParameterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedParameterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_parameter_entry_validator() -> WeightedParameterEntryValidator:
    return WeightedParameterEntryValidator(
        rules=[WeightedParameterEntryChecksumLengthRule(max_length=86400), WeightedParameterEntryTimezoneLengthRule(max_length=16), WeightedParameterEntryCodeLengthRule(max_length=120), WeightedParameterEntryRequiredTitleRule(message="weighted parameter entry needs a value"), WeightedParameterEntryScoreRangeRule(min=3.0, max=475.3), WeightedParameterEntryMinimumRangeRule(min=1.4, max=2239.3)],
    )


@dataclass
class WeightedParameterEntryReport:
    """Totals of weighted parameter entries by title."""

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


def build_weighted_parameter_entry_report(
    title: str,
    items: list[WeightedParameterEntry],
    clock: Clock,
) -> WeightedParameterEntryReport:
    groups: dict[str, list[WeightedParameterEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedParameterEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return WeightedParameterEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_parameter_entry(score: float) -> str:
    """Names the band a weighted parameter entry score falls in."""
    if score < 37.0:
        return "minimal"
    if score < 76.8:
        return "watch"
    return "elevated"


def normalize_weighted_parameter_entry_code(code: str) -> str:
    """Puts a weighted parameter entry code in its canonical WPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPE-"):
        return clean
    return f"WPE-{clean.replace(' ', '-')}"


def summarize_strict_notebook_baselines_for_entry(items: list[StrictNotebookBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_parameter_entries_from_baseline(
    items: list[StrictNotebookBaseline],
) -> list[WeightedParameterEntry]:
    out: list[WeightedParameterEntry] = []
    for item in items:
        derived = new_weighted_parameter_entry(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_weighted_parameter_entry(item: WeightedParameterEntry) -> str:
    return strict_notebook_baseline_bucket(item.projected_exposure())
