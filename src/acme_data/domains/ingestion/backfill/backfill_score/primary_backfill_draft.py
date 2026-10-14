"""Primary backfill drafts: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryBackfillDraftStatus(StrEnum):
    """Where a primary backfill draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryBackfillDraft:
    """A primary backfill draft as the backfill team keeps it."""

    code: str
    title: str
    segment: str
    tags: list[str]
    pinned: bool
    weight: float
    freshness_hours: int
    external_ref: str
    feature_name: str
    job_id: str
    minimum: float
    status: PrimaryBackfillDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBackfillDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryBackfillDraftStatus) -> bool:
        match self.status:
            case PrimaryBackfillDraftStatus.PROPOSED:
                match next_:
                    case PrimaryBackfillDraftStatus.REJECTED:
                        return True
                return False
            case PrimaryBackfillDraftStatus.APPROVED:
                match next_:
                    case PrimaryBackfillDraftStatus.REJECTED:
                        return True
                return False
            case PrimaryBackfillDraftStatus.REJECTED:
                return next_ == PrimaryBackfillDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryBackfillDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary backfill draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.weight - self.minimum, 2)

    def copy(self) -> PrimaryBackfillDraft:
        return PrimaryBackfillDraft(
            code=self.code,
            title=self.title,
            segment=self.segment,
            tags=self.tags,
            pinned=self.pinned,
            weight=self.weight,
            freshness_hours=self.freshness_hours,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            job_id=self.job_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_backfill_draft(code: str, title: str) -> PrimaryBackfillDraft:
    """Starts a primary backfill draft in status proposed."""
    return PrimaryBackfillDraft(
        code=code,
        title=title,
        segment="",
        tags=[],
        pinned=False,
        weight=0.0,
        freshness_hours=0,
        external_ref="",
        feature_name="",
        job_id="",
        minimum=0.0,
        status=PrimaryBackfillDraftStatus.PROPOSED,
    )


class PrimaryBackfillDraftRule(Protocol):
    """A rule a primary backfill draft must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBackfillDraft) -> list[str]: ...


@dataclass
class PrimaryBackfillDraftCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryBackfillDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBackfillDraftSegmentLengthRule:
    max_length: int

    def check(self, item: PrimaryBackfillDraft) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBackfillDraftRequiredExternalRefRule:
    message: str

    def check(self, item: PrimaryBackfillDraft) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBackfillDraftValidator:
    """Runs every rule of a primary backfill draft."""

    rules: list[PrimaryBackfillDraftRule]

    def validate(self, item: PrimaryBackfillDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryBackfillDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBackfillDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_backfill_draft_validator() -> PrimaryBackfillDraftValidator:
    return PrimaryBackfillDraftValidator(
        rules=[PrimaryBackfillDraftCodeLengthRule(max_length=255), PrimaryBackfillDraftSegmentLengthRule(max_length=16), PrimaryBackfillDraftRequiredExternalRefRule(message="primary backfill draft needs a value")],
    )


@dataclass
class PrimaryBackfillDraftView:
    """How screens and exports show a primary backfill draft."""

    code: str
    title: str
    segment_text: str
    pinned: str
    weight: str
    freshness_hours: str
    external_ref: str
    feature_name: str
    job_id: str
    minimum: str
    status_label: str


def to_primary_backfill_draft_view(item: PrimaryBackfillDraft) -> PrimaryBackfillDraftView:
    return PrimaryBackfillDraftView(
        code=item.code,
        title=truncate(item.title, 40),
        segment_text=truncate(item.segment, 80),
        pinned=f"{item.pinned}",
        weight=format(item.weight, ".2f"),
        freshness_hours=str(item.freshness_hours),
        external_ref=item.external_ref,
        feature_name=truncate(item.feature_name, 64),
        job_id=item.job_id,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_backfill_draft_views(items: list[PrimaryBackfillDraft]) -> list[PrimaryBackfillDraftView]:
    views: list[PrimaryBackfillDraftView] = []
    for item in items:
        views.append(to_primary_backfill_draft_view(item))
    return views


def sum_primary_backfill_draft_view(view: PrimaryBackfillDraftView) -> float:
    parsed_weight = float(view.weight)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_minimum = float(view.minimum)
    return parsed_weight + float(parsed_freshness_hours) + parsed_minimum


@dataclass
class PrimaryBackfillDraftReport:
    """Totals of primary backfill drafts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_backfill_draft_report(
    title: str,
    items: list[PrimaryBackfillDraft],
    clock: Clock,
) -> PrimaryBackfillDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryBackfillDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_backfill_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_primary_backfill_draft_code(code: str) -> str:
    """Puts a primary backfill draft code in its canonical PBD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBD-"):
        return clean
    return f"PBD-{clean.replace(' ', '-')}"
