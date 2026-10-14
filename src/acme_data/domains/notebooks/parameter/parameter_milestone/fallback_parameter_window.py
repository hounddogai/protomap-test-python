"""Fallback parameter windows: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackParameterWindowStatus(StrEnum):
    """Where a fallback parameter window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackParameterWindow:
    """A fallback parameter window as the parameter team keeps it."""

    code: str
    name: str
    watermark: int
    reviewer: str
    version: int
    sample_rate: float
    owner_team: str
    bytes_scanned: int
    active: bool
    tags: list[str]
    status: FallbackParameterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterWindowStatus) -> bool:
        match self.status:
            case FallbackParameterWindowStatus.CREATED:
                match next_:
                    case FallbackParameterWindowStatus.VALIDATED | FallbackParameterWindowStatus.RETIRED:
                        return True
                return False
            case FallbackParameterWindowStatus.VALIDATED:
                match next_:
                    case FallbackParameterWindowStatus.PUBLISHED:
                        return True
                return False
            case FallbackParameterWindowStatus.PUBLISHED:
                return next_ == FallbackParameterWindowStatus.RETIRED
        return False

    def move_to(self, next_: FallbackParameterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'fallback parameter window'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.watermark) * float(self.version), 2)

    def copy(self) -> FallbackParameterWindow:
        return FallbackParameterWindow(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            reviewer=self.reviewer,
            version=self.version,
            sample_rate=self.sample_rate,
            owner_team=self.owner_team,
            bytes_scanned=self.bytes_scanned,
            active=self.active,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_parameter_window(code: str, name: str) -> FallbackParameterWindow:
    """Starts a fallback parameter window in status created."""
    return FallbackParameterWindow(
        code=code,
        name=name,
        watermark=0,
        reviewer="",
        version=0,
        sample_rate=0.0,
        owner_team="",
        bytes_scanned=0,
        active=False,
        tags=[],
        status=FallbackParameterWindowStatus.CREATED,
    )


class FallbackParameterWindowRule(Protocol):
    """A rule a fallback parameter window must pass. Check returns its problems, or none."""

    def check(self, item: FallbackParameterWindow) -> list[str]: ...


@dataclass
class FallbackParameterWindowNameLengthRule:
    max_length: int

    def check(self, item: FallbackParameterWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterWindowRequiredNameRule:
    message: str

    def check(self, item: FallbackParameterWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackParameterWindowRequiredCodeRule:
    message: str

    def check(self, item: FallbackParameterWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackParameterWindowValidator:
    """Runs every rule of a fallback parameter window."""

    rules: list[FallbackParameterWindowRule]

    def validate(self, item: FallbackParameterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackParameterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackParameterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_parameter_window_validator() -> FallbackParameterWindowValidator:
    return FallbackParameterWindowValidator(
        rules=[FallbackParameterWindowNameLengthRule(max_length=1000), FallbackParameterWindowRequiredNameRule(message="fallback parameter window needs a value"), FallbackParameterWindowRequiredCodeRule(message="fallback parameter window needs an entry")],
    )


@dataclass
class FallbackParameterWindowReport:
    """Totals of fallback parameter windows by owner team."""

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


def build_fallback_parameter_window_report(
    title: str,
    items: list[FallbackParameterWindow],
    clock: Clock,
) -> FallbackParameterWindowReport:
    groups: dict[str, list[FallbackParameterWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackParameterWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return FallbackParameterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_parameter_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_parameter_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_fallback_parameter_window_code(code: str) -> str:
    """Puts a fallback parameter window code in its canonical FPW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FPW-"):
        return clean
    return f"FPW-{clean.replace(' ', '-')}"
