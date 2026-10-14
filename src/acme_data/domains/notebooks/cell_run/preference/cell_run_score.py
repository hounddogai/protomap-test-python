"""Cell run scores: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunScoreStatus(StrEnum):
    """Where a cell run score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CellRunScore:
    """A cell run score. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    timezone: str
    weight: float
    notes: str
    owner_team: str
    revision: int
    currency: str
    description: str
    status: CellRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CellRunScoreStatus) -> bool:
        match self.status:
            case CellRunScoreStatus.IDLE:
                return next_ == CellRunScoreStatus.READY or next_ == CellRunScoreStatus.STOPPED
            case CellRunScoreStatus.WARMING:
                match next_:
                    case CellRunScoreStatus.READY | CellRunScoreStatus.STOPPED:
                        return True
                return False
            case CellRunScoreStatus.READY:
                match next_:
                    case CellRunScoreStatus.DRAINING | CellRunScoreStatus.STOPPED:
                        return True
                return False
            case CellRunScoreStatus.DRAINING:
                match next_:
                    case CellRunScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'cell run score'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.sequence) - self.weight, 2)

    def copy(self) -> CellRunScore:
        return CellRunScore(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            timezone=self.timezone,
            weight=self.weight,
            notes=self.notes,
            owner_team=self.owner_team,
            revision=self.revision,
            currency=self.currency,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cell_run_score(code: str, label: str) -> CellRunScore:
    """Starts a cell run score in status idle."""
    return CellRunScore(
        code=code,
        label=label,
        sequence=0,
        timezone="",
        weight=0.0,
        notes="",
        owner_team="",
        revision=0,
        currency="",
        description="",
        status=CellRunScoreStatus.IDLE,
    )


class CellRunScoreRule(Protocol):
    """A rule a cell run score must pass. Check returns its problems, or none."""

    def check(self, item: CellRunScore) -> list[str]: ...


@dataclass
class CellRunScoreRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CellRunScore) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class CellRunScoreRequiredLabelRule:
    message: str

    def check(self, item: CellRunScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunScoreWeightRangeRule:
    min: float
    max: float

    def check(self, item: CellRunScore) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunScoreNotesLengthRule:
    max_length: int

    def check(self, item: CellRunScore) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunScoreCodePrefixRule:
    prefix: str

    def check(self, item: CellRunScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunScoreRequiredTimezoneRule:
    message: str

    def check(self, item: CellRunScore) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunScoreValidator:
    """Runs every rule of a cell run score."""

    rules: list[CellRunScoreRule]

    def validate(self, item: CellRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_score_validator() -> CellRunScoreValidator:
    return CellRunScoreValidator(
        rules=[CellRunScoreRevisionRangeRule(min=80, max=80), CellRunScoreRequiredLabelRule(message="cell run score needs an entry"), CellRunScoreWeightRangeRule(min=5.7, max=4077.7), CellRunScoreNotesLengthRule(max_length=80), CellRunScoreCodePrefixRule(prefix="OPS"), CellRunScoreRequiredTimezoneRule(message="cell run score needs this field")],
    )


@dataclass
class CellRunScoreView:
    """How screens and exports show a cell run score."""

    code: str
    label: str
    sequence: str
    timezone: str
    weight: str
    notes: str
    owner_team: str
    revision: str
    currency: str
    description_text: str
    status_label: str


def to_cell_run_score_view(item: CellRunScore) -> CellRunScoreView:
    return CellRunScoreView(
        code=item.code,
        label=truncate(item.label, 120),
        sequence=str(item.sequence),
        timezone=item.timezone,
        weight=format(item.weight, ".2f"),
        notes=item.notes,
        owner_team=item.owner_team,
        revision=str(item.revision),
        currency=item.currency,
        description_text=truncate(item.description, 120),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_score_views(items: list[CellRunScore]) -> list[CellRunScoreView]:
    views: list[CellRunScoreView] = []
    for item in items:
        views.append(to_cell_run_score_view(item))
    return views


def sum_cell_run_score_view(view: CellRunScoreView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_weight = float(view.weight)
    parsed_revision = int(view.revision)
    return float(parsed_sequence) + parsed_weight + float(parsed_revision)


@dataclass
class CellRunScoreReport:
    """Totals of cell run scores by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_cell_run_score_report(title: str, items: list[CellRunScore], clock: Clock) -> CellRunScoreReport:
    groups: dict[str, list[CellRunScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return CellRunScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def cell_run_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
