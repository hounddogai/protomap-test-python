"""Analysis proposals: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.ledger.metric_review import classify_metric_review
from acme_data.domains.experimentation.metric.ledger.primary_metric_ledger import PrimaryMetricLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisProposalStatus(StrEnum):
    """Where a analysis proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AnalysisProposal:
    """A analysis proposal. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    tags: list[str]
    rate: float
    status: AnalysisProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AnalysisProposalStatus) -> bool:
        match self.status:
            case AnalysisProposalStatus.DRAFT:
                match next_:
                    case AnalysisProposalStatus.PENDING:
                        return True
                return False
            case AnalysisProposalStatus.PENDING:
                return next_ == AnalysisProposalStatus.SUSPENDED
            case AnalysisProposalStatus.ACTIVE:
                match next_:
                    case AnalysisProposalStatus.CLOSED:
                        return True
                return False
            case AnalysisProposalStatus.SUSPENDED:
                match next_:
                    case AnalysisProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> AnalysisProposal:
        return AnalysisProposal(
            code=self.code,
            name=self.name,
            currency=self.currency,
            tags=self.tags,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_proposal(code: str, name: str) -> AnalysisProposal:
    """Starts a analysis proposal in status draft."""
    return AnalysisProposal(
        code=code,
        name=name,
        currency="",
        tags=[],
        rate=0.0,
        status=AnalysisProposalStatus.DRAFT,
    )


class AnalysisProposalRule(Protocol):
    """A rule a analysis proposal must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisProposal) -> list[str]: ...


@dataclass
class AnalysisProposalCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisProposalRateRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisProposal) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisProposalTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AnalysisProposal) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AnalysisProposalNameLengthRule:
    max_length: int

    def check(self, item: AnalysisProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisProposalValidator:
    """Runs every rule of a analysis proposal."""

    rules: list[AnalysisProposalRule]

    def validate(self, item: AnalysisProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_proposal_validator() -> AnalysisProposalValidator:
    return AnalysisProposalValidator(
        rules=[AnalysisProposalCodeLengthRule(max_length=32), AnalysisProposalRateRangeRule(min=6.4, max=3702.2), AnalysisProposalTagsLimitRule(max_count=32, banned=["scheduled", "regional", "seasonal"]), AnalysisProposalNameLengthRule(max_length=255)],
    )


@dataclass
class AnalysisProposalReport:
    """Totals of analysis proposals by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_analysis_proposal_report(
    title: str,
    items: list[AnalysisProposal],
    clock: Clock,
) -> AnalysisProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53451.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53451.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_analysis_proposal_code(code: str) -> str:
    """Puts a analysis proposal code in its canonical AP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AP-"):
        return clean
    return f"AP-{clean.replace(' ', '-')}"


def analysis_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_analysis_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_metric_ledgers_for_proposal(items: list[PrimaryMetricLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_analysis_proposals_from_ledger(items: list[PrimaryMetricLedger]) -> list[AnalysisProposal]:
    out: list[AnalysisProposal] = []
    for item in items:
        derived = new_analysis_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_analysis_proposal(item: AnalysisProposal) -> str:
    return classify_metric_review(item.measured_value())
