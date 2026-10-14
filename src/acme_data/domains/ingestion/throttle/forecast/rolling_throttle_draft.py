"""Rolling throttle drafts: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.checkpoint.mapping_override import classify_mapping_override
from acme_data.domains.ingestion.mapping.checkpoint.pending_mapping_window import PendingMappingWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingThrottleDraftStatus(StrEnum):
    """Where a rolling throttle draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingThrottleDraft:
    """The record of a rolling throttle draft and its current status."""

    code: str
    title: str
    notes: str
    freshness_hours: int
    weight: float
    maximum: float
    attributes: dict[str, str]
    owner_team: str
    status: RollingThrottleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingThrottleDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingThrottleDraftStatus) -> bool:
        match self.status:
            case RollingThrottleDraftStatus.DRAFT:
                match next_:
                    case RollingThrottleDraftStatus.PENDING | RollingThrottleDraftStatus.CLOSED:
                        return True
                return False
            case RollingThrottleDraftStatus.PENDING:
                match next_:
                    case RollingThrottleDraftStatus.SUSPENDED | RollingThrottleDraftStatus.CLOSED:
                        return True
                return False
            case RollingThrottleDraftStatus.ACTIVE:
                return next_ == RollingThrottleDraftStatus.SUSPENDED or next_ == RollingThrottleDraftStatus.CLOSED
            case RollingThrottleDraftStatus.SUSPENDED:
                match next_:
                    case RollingThrottleDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingThrottleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling throttle draft {self.code} cannot move from {self.status} to {next_}")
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

    def net_total(self) -> float:
        return round(float(self.freshness_hours) + self.weight, 2)

    def copy(self) -> RollingThrottleDraft:
        return RollingThrottleDraft(
            code=self.code,
            title=self.title,
            notes=self.notes,
            freshness_hours=self.freshness_hours,
            weight=self.weight,
            maximum=self.maximum,
            attributes=self.attributes,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_throttle_draft(code: str, title: str) -> RollingThrottleDraft:
    """Starts a rolling throttle draft in status draft."""
    return RollingThrottleDraft(
        code=code,
        title=title,
        notes="",
        freshness_hours=0,
        weight=0.0,
        maximum=0.0,
        attributes={},
        owner_team="",
        status=RollingThrottleDraftStatus.DRAFT,
    )


class RollingThrottleDraftRule(Protocol):
    """A rule a rolling throttle draft must pass. Check returns its problems, or none."""

    def check(self, item: RollingThrottleDraft) -> list[str]: ...


@dataclass
class RollingThrottleDraftWeightRangeRule:
    min: float
    max: float

    def check(self, item: RollingThrottleDraft) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingThrottleDraftMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingThrottleDraft) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingThrottleDraftNotesLengthRule:
    max_length: int

    def check(self, item: RollingThrottleDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottleDraftTitleLengthRule:
    max_length: int

    def check(self, item: RollingThrottleDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottleDraftOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingThrottleDraft) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottleDraftValidator:
    """Runs every rule of a rolling throttle draft."""

    rules: list[RollingThrottleDraftRule]

    def validate(self, item: RollingThrottleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingThrottleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingThrottleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_throttle_draft_validator() -> RollingThrottleDraftValidator:
    return RollingThrottleDraftValidator(
        rules=[RollingThrottleDraftWeightRangeRule(min=3.2, max=3962.9), RollingThrottleDraftMaximumRangeRule(min=0.1, max=4504.8), RollingThrottleDraftNotesLengthRule(max_length=3600), RollingThrottleDraftTitleLengthRule(max_length=32), RollingThrottleDraftOwnerTeamLengthRule(max_length=80)],
    )


@dataclass
class RollingThrottleDraftView:
    """How screens and exports show a rolling throttle draft."""

    code: str
    title_text: str
    notes_text: str
    freshness_hours: str
    weight: str
    maximum: str
    owner_team: str
    status_label: str


def to_rolling_throttle_draft_view(item: RollingThrottleDraft) -> RollingThrottleDraftView:
    return RollingThrottleDraftView(
        code=item.code,
        title_text=item.title,
        notes_text=truncate(item.notes, 40),
        freshness_hours=str(item.freshness_hours),
        weight=format(item.weight, ".2f"),
        maximum=format(item.maximum, ".2f"),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_throttle_draft_views(items: list[RollingThrottleDraft]) -> list[RollingThrottleDraftView]:
    views: list[RollingThrottleDraftView] = []
    for item in items:
        views.append(to_rolling_throttle_draft_view(item))
    return views


def sum_rolling_throttle_draft_view(view: RollingThrottleDraftView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_weight = float(view.weight)
    parsed_maximum = float(view.maximum)
    return float(parsed_freshness_hours) + parsed_weight + parsed_maximum


@dataclass
class RollingThrottleDraftReport:
    """Totals of rolling throttle drafts by owner team."""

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


def build_rolling_throttle_draft_report(
    title: str,
    items: list[RollingThrottleDraft],
    clock: Clock,
) -> RollingThrottleDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingThrottleDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_throttle_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_rolling_throttle_draft_code(code: str) -> str:
    """Puts a rolling throttle draft code in its canonical RTD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTD-"):
        return clean
    return f"RTD-{clean.replace(' ', '-')}"


def rolling_throttle_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47091.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47091.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_throttle_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_pending_mapping_windows_for_draft(items: list[PendingMappingWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_rolling_throttle_drafts_from_window(items: list[PendingMappingWindow]) -> list[RollingThrottleDraft]:
    out: list[RollingThrottleDraft] = []
    for item in items:
        derived = new_rolling_throttle_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_rolling_throttle_draft(item: RollingThrottleDraft) -> str:
    return classify_mapping_override(item.net_total())
