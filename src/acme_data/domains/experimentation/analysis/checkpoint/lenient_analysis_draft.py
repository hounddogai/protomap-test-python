"""Lenient analysis drafts: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.audit.seasonal_guardrail_audit import (
    SeasonalGuardrailAudit,
    normalize_seasonal_guardrail_audit_code,
)
from acme_data.domains.experimentation.metric.forecast.lenient_metric_reservation import (
    LenientMetricReservation,
    normalize_lenient_metric_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientAnalysisDraftStatus(StrEnum):
    """Where a lenient analysis draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientAnalysisDraft:
    """One lenient analysis draft, with what the planners need to act on it."""

    code: str
    title: str
    archived: bool
    name: str
    dataset_id: str
    ceiling: float
    revision: int
    status: LenientAnalysisDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAnalysisDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientAnalysisDraftStatus) -> bool:
        match self.status:
            case LenientAnalysisDraftStatus.DRAFT:
                return next_ == LenientAnalysisDraftStatus.PENDING
            case LenientAnalysisDraftStatus.PENDING:
                return next_ == LenientAnalysisDraftStatus.SUSPENDED or next_ == LenientAnalysisDraftStatus.CLOSED
            case LenientAnalysisDraftStatus.ACTIVE:
                return next_ == LenientAnalysisDraftStatus.CLOSED
            case LenientAnalysisDraftStatus.SUSPENDED:
                return next_ == LenientAnalysisDraftStatus.CLOSED
        return False

    def move_to(self, next_: LenientAnalysisDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient analysis draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'lenient analysis draft'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.ceiling + float(self.revision), 2)

    def copy(self) -> LenientAnalysisDraft:
        return LenientAnalysisDraft(
            code=self.code,
            title=self.title,
            archived=self.archived,
            name=self.name,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_analysis_draft(code: str, title: str) -> LenientAnalysisDraft:
    """Starts a lenient analysis draft in status draft."""
    return LenientAnalysisDraft(
        code=code,
        title=title,
        archived=False,
        name="",
        dataset_id="",
        ceiling=0.0,
        revision=0,
        status=LenientAnalysisDraftStatus.DRAFT,
    )


class LenientAnalysisDraftRule(Protocol):
    """A rule a lenient analysis draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientAnalysisDraft) -> list[str]: ...


@dataclass
class LenientAnalysisDraftRequiredDatasetIdRule:
    message: str

    def check(self, item: LenientAnalysisDraft) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAnalysisDraftArchivedGuardRule:
    limit: float

    def check(self, item: LenientAnalysisDraft) -> list[str]:
        if item.archived and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while archived"]
        return []


@dataclass
class LenientAnalysisDraftDatasetIdLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisDraft) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisDraftValidator:
    """Runs every rule of a lenient analysis draft."""

    rules: list[LenientAnalysisDraftRule]

    def validate(self, item: LenientAnalysisDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientAnalysisDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAnalysisDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_analysis_draft_validator() -> LenientAnalysisDraftValidator:
    return LenientAnalysisDraftValidator(
        rules=[LenientAnalysisDraftRequiredDatasetIdRule(message="lenient analysis draft needs a value"), LenientAnalysisDraftArchivedGuardRule(limit=3.6), LenientAnalysisDraftDatasetIdLengthRule(max_length=16)],
    )


@dataclass
class LenientAnalysisDraftView:
    """How screens and exports show a lenient analysis draft."""

    code_text: str
    title: str
    archived: str
    name_text: str
    dataset_id: str
    ceiling: str
    revision: str
    status_label: str


def to_lenient_analysis_draft_view(item: LenientAnalysisDraft) -> LenientAnalysisDraftView:
    return LenientAnalysisDraftView(
        code_text=item.code,
        title=item.title,
        archived=f"{item.archived}",
        name_text=item.name,
        dataset_id=item.dataset_id,
        ceiling=format(item.ceiling, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_analysis_draft_views(items: list[LenientAnalysisDraft]) -> list[LenientAnalysisDraftView]:
    views: list[LenientAnalysisDraftView] = []
    for item in items:
        views.append(to_lenient_analysis_draft_view(item))
    return views


def sum_lenient_analysis_draft_view(view: LenientAnalysisDraftView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_revision = int(view.revision)
    return parsed_ceiling + float(parsed_revision)


@dataclass
class LenientAnalysisDraftReport:
    """Totals of lenient analysis drafts by title."""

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


def build_lenient_analysis_draft_report(
    title: str,
    items: list[LenientAnalysisDraft],
    clock: Clock,
) -> LenientAnalysisDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientAnalysisDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_analysis_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67685.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67685.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_analysis_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-analysis-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_analysis_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_seasonal_guardrail_audits_for_draft(items: list[SeasonalGuardrailAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_analysis_drafts_from_audit(items: list[SeasonalGuardrailAudit]) -> list[LenientAnalysisDraft]:
    out: list[LenientAnalysisDraft] = []
    for item in items:
        derived = new_lenient_analysis_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_lenient_analysis_draft(item: LenientAnalysisDraft) -> str:
    return normalize_seasonal_guardrail_audit_code(item.code)


def summarize_lenient_metric_reservations_for_draft(items: list[LenientMetricReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_lenient_analysis_drafts_from_reservation(
    items: list[LenientMetricReservation],
) -> list[LenientAnalysisDraft]:
    out: list[LenientAnalysisDraft] = []
    for item in items:
        derived = new_lenient_analysis_draft(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_lenient_analysis_draft(item: LenientAnalysisDraft) -> str:
    return normalize_lenient_metric_reservation_code(item.code)
