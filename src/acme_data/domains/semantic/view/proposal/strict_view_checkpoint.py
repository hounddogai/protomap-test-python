"""Strict view checkpoints: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.reservation.legacy_view_checkpoint import legacy_view_checkpoint_weight
from acme_data.domains.semantic.view.reservation.view_audit import ViewAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictViewCheckpointStatus(StrEnum):
    """Where a strict view checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictViewCheckpoint:
    """A strict view checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    version: int
    phone: str
    job_id: str
    ratio: float
    owner_team: str
    row_count: int
    status: StrictViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictViewCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictViewCheckpointStatus) -> bool:
        match self.status:
            case StrictViewCheckpointStatus.REQUESTED:
                match next_:
                    case StrictViewCheckpointStatus.REVOKED | StrictViewCheckpointStatus.EXPIRED:
                        return True
                return False
            case StrictViewCheckpointStatus.GRANTED:
                match next_:
                    case StrictViewCheckpointStatus.REVOKED | StrictViewCheckpointStatus.EXPIRED:
                        return True
                return False
            case StrictViewCheckpointStatus.REVOKED:
                return next_ == StrictViewCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: StrictViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'strict view checkpoint'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.budget - float(self.row_count), 2)

    def copy(self) -> StrictViewCheckpoint:
        return StrictViewCheckpoint(
            code=self.code,
            name=self.name,
            budget=self.budget,
            version=self.version,
            phone=self.phone,
            job_id=self.job_id,
            ratio=self.ratio,
            owner_team=self.owner_team,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_view_checkpoint(code: str, name: str) -> StrictViewCheckpoint:
    """Starts a strict view checkpoint in status requested."""
    return StrictViewCheckpoint(
        code=code,
        name=name,
        budget=0.0,
        version=0,
        phone="",
        job_id="",
        ratio=0.0,
        owner_team="",
        row_count=0,
        status=StrictViewCheckpointStatus.REQUESTED,
    )


class StrictViewCheckpointRule(Protocol):
    """A rule a strict view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictViewCheckpoint) -> list[str]: ...


@dataclass
class StrictViewCheckpointRequiredJobIdRule:
    message: str

    def check(self, item: StrictViewCheckpoint) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictViewCheckpointRowCountRangeRule:
    min: int
    max: int

    def check(self, item: StrictViewCheckpoint) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class StrictViewCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictViewCheckpoint) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictViewCheckpointRequiredPhoneRule:
    message: str

    def check(self, item: StrictViewCheckpoint) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictViewCheckpointValidator:
    """Runs every rule of a strict view checkpoint."""

    rules: list[StrictViewCheckpointRule]

    def validate(self, item: StrictViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_view_checkpoint_validator() -> StrictViewCheckpointValidator:
    return StrictViewCheckpointValidator(
        rules=[StrictViewCheckpointRequiredJobIdRule(message="strict view checkpoint needs a value"), StrictViewCheckpointRowCountRangeRule(min=80, max=120), StrictViewCheckpointVersionRangeRule(min=255, max=3600), StrictViewCheckpointRequiredPhoneRule(message="strict view checkpoint needs this field")],
    )


@dataclass
class StrictViewCheckpointView:
    """How screens and exports show a strict view checkpoint."""

    code: str
    name: str
    budget: str
    version: str
    phone: str
    job_id: str
    ratio: str
    owner_team_text: str
    row_count: str
    status_label: str


def to_strict_view_checkpoint_view(item: StrictViewCheckpoint) -> StrictViewCheckpointView:
    return StrictViewCheckpointView(
        code=item.code,
        name=item.name,
        budget=format(item.budget, ".2f"),
        version=str(item.version),
        phone=item.phone,
        job_id=item.job_id,
        ratio=format(item.ratio, ".2f"),
        owner_team_text=item.owner_team,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_strict_view_checkpoint_views(items: list[StrictViewCheckpoint]) -> list[StrictViewCheckpointView]:
    views: list[StrictViewCheckpointView] = []
    for item in items:
        views.append(to_strict_view_checkpoint_view(item))
    return views


def sum_strict_view_checkpoint_view(view: StrictViewCheckpointView) -> float:
    parsed_budget = float(view.budget)
    parsed_version = int(view.version)
    parsed_ratio = float(view.ratio)
    return parsed_budget + float(parsed_version) + parsed_ratio


@dataclass
class StrictViewCheckpointReport:
    """Totals of strict view checkpoints by owner team."""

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


def build_strict_view_checkpoint_report(
    title: str,
    items: list[StrictViewCheckpoint],
    clock: Clock,
) -> StrictViewCheckpointReport:
    groups: dict[str, list[StrictViewCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictViewCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return StrictViewCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_view_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62196.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62196.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_view_checkpoint(score: float) -> str:
    """Names the band a strict view checkpoint score falls in."""
    if score < 2.4:
        return "high"
    if score < 2.6:
        return "low"
    return "critical"


def summarize_view_audits_for_checkpoint(items: list[ViewAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_strict_view_checkpoints_from_audit(items: list[ViewAudit]) -> list[StrictViewCheckpoint]:
    out: list[StrictViewCheckpoint] = []
    for item in items:
        derived = new_strict_view_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_strict_view_checkpoint(item: StrictViewCheckpoint) -> float:
    return legacy_view_checkpoint_weight(8, True)
