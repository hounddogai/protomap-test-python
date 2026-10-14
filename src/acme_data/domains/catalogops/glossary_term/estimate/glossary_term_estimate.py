"""Glossary term estimates: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.draft.glossary_term_draft import GlossaryTermDraft
from acme_data.domains.catalogops.glossary_term.draft.glossary_term_profile import glossary_term_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermEstimateStatus(StrEnum):
    """Where a glossary term estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlossaryTermEstimate:
    """A glossary term estimate as the glossary term team keeps it."""

    code: str
    label: str
    channel: str
    created_at: int
    active: bool
    status: GlossaryTermEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermEstimateStatus) -> bool:
        match self.status:
            case GlossaryTermEstimateStatus.PLANNED:
                match next_:
                    case GlossaryTermEstimateStatus.SCHEDULED:
                        return True
                return False
            case GlossaryTermEstimateStatus.SCHEDULED:
                match next_:
                    case GlossaryTermEstimateStatus.IN_PROGRESS | GlossaryTermEstimateStatus.COMPLETED:
                        return True
                return False
            case GlossaryTermEstimateStatus.IN_PROGRESS:
                return next_ == GlossaryTermEstimateStatus.COMPLETED or next_ == GlossaryTermEstimateStatus.CANCELLED
            case GlossaryTermEstimateStatus.COMPLETED:
                return next_ == GlossaryTermEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: GlossaryTermEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'glossary term estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> GlossaryTermEstimate:
        return GlossaryTermEstimate(
            code=self.code,
            label=self.label,
            channel=self.channel,
            created_at=self.created_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_glossary_term_estimate(code: str, label: str) -> GlossaryTermEstimate:
    """Starts a glossary term estimate in status planned."""
    return GlossaryTermEstimate(
        code=code,
        label=label,
        channel="",
        created_at=0,
        active=False,
        status=GlossaryTermEstimateStatus.PLANNED,
    )


class GlossaryTermEstimateRule(Protocol):
    """A rule a glossary term estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermEstimate) -> list[str]: ...


@dataclass
class GlossaryTermEstimateChannelLengthRule:
    max_length: int

    def check(self, item: GlossaryTermEstimate) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermEstimateRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermEstimateLabelLengthRule:
    max_length: int

    def check(self, item: GlossaryTermEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermEstimateValidator:
    """Runs every rule of a glossary term estimate."""

    rules: list[GlossaryTermEstimateRule]

    def validate(self, item: GlossaryTermEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_estimate_validator() -> GlossaryTermEstimateValidator:
    return GlossaryTermEstimateValidator(
        rules=[GlossaryTermEstimateChannelLengthRule(max_length=86400), GlossaryTermEstimateRequiredCodeRule(message="glossary term estimate needs this field"), GlossaryTermEstimateLabelLengthRule(max_length=3600)],
    )


@dataclass
class GlossaryTermEstimateReport:
    """Totals of glossary term estimates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_glossary_term_estimate_report(
    title: str,
    items: list[GlossaryTermEstimate],
    clock: Clock,
) -> GlossaryTermEstimateReport:
    groups: dict[str, list[GlossaryTermEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlossaryTermEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_glossary_term_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def glossary_term_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def glossary_term_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30582.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30582.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_glossary_term_drafts_for_estimate(items: list[GlossaryTermDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_glossary_term_estimates_from_draft(items: list[GlossaryTermDraft]) -> list[GlossaryTermEstimate]:
    out: list[GlossaryTermEstimate] = []
    for item in items:
        derived = new_glossary_term_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_glossary_term_estimate(item: GlossaryTermEstimate) -> float:
    return glossary_term_profile_weight(7, True)
