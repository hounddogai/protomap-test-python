"""Weighted export proposals: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedExportProposalStatus(StrEnum):
    """Where a weighted export proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedExportProposal:
    """A weighted export proposal. Its code is unique within a tenant."""

    code: str
    title: str
    name: str
    unit: str
    approved: bool
    category: str
    version: int
    quantity: int
    active: bool
    drift: float
    bytes_scanned: int
    status: WeightedExportProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedExportProposalStatus) -> bool:
        match self.status:
            case WeightedExportProposalStatus.NEW:
                return next_ == WeightedExportProposalStatus.QUEUED or next_ == WeightedExportProposalStatus.RUNNING
            case WeightedExportProposalStatus.QUEUED:
                return next_ == WeightedExportProposalStatus.RUNNING
            case WeightedExportProposalStatus.RUNNING:
                match next_:
                    case WeightedExportProposalStatus.DONE | WeightedExportProposalStatus.FAILED:
                        return True
                return False
            case WeightedExportProposalStatus.DONE:
                match next_:
                    case WeightedExportProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExportProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'weighted export proposal'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.quantity) * float(self.version), 2)

    def copy(self) -> WeightedExportProposal:
        return WeightedExportProposal(
            code=self.code,
            title=self.title,
            name=self.name,
            unit=self.unit,
            approved=self.approved,
            category=self.category,
            version=self.version,
            quantity=self.quantity,
            active=self.active,
            drift=self.drift,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_export_proposal(code: str, title: str) -> WeightedExportProposal:
    """Starts a weighted export proposal in status new."""
    return WeightedExportProposal(
        code=code,
        title=title,
        name="",
        unit="",
        approved=False,
        category="",
        version=0,
        quantity=0,
        active=False,
        drift=0.0,
        bytes_scanned=0,
        status=WeightedExportProposalStatus.NEW,
    )


class WeightedExportProposalRule(Protocol):
    """A rule a weighted export proposal must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExportProposal) -> list[str]: ...


@dataclass
class WeightedExportProposalTitleLengthRule:
    max_length: int

    def check(self, item: WeightedExportProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportProposalRequiredCodeRule:
    message: str

    def check(self, item: WeightedExportProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportProposalUnitLengthRule:
    max_length: int

    def check(self, item: WeightedExportProposal) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportProposalVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExportProposal) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class WeightedExportProposalApprovedGuardRule:
    limit: int

    def check(self, item: WeightedExportProposal) -> list[str]:
        if item.approved and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while approved"]
        return []


@dataclass
class WeightedExportProposalValidator:
    """Runs every rule of a weighted export proposal."""

    rules: list[WeightedExportProposalRule]

    def validate(self, item: WeightedExportProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExportProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExportProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_export_proposal_validator() -> WeightedExportProposalValidator:
    return WeightedExportProposalValidator(
        rules=[WeightedExportProposalTitleLengthRule(max_length=32), WeightedExportProposalRequiredCodeRule(message="weighted export proposal needs a value"), WeightedExportProposalUnitLengthRule(max_length=3600), WeightedExportProposalVersionRangeRule(min=64, max=120), WeightedExportProposalApprovedGuardRule(limit=255)],
    )


@dataclass
class WeightedExportProposalView:
    """How screens and exports show a weighted export proposal."""

    code_text: str
    title: str
    name: str
    unit: str
    approved: str
    category: str
    version_text: str
    quantity: str
    active: str
    drift: str
    bytes_scanned: str
    status_label: str


def to_weighted_export_proposal_view(item: WeightedExportProposal) -> WeightedExportProposalView:
    return WeightedExportProposalView(
        code_text=item.code,
        title=item.title,
        name=item.name,
        unit=truncate(item.unit, 40),
        approved=f"{item.approved}",
        category=truncate(item.category, 120),
        version_text=str(item.version),
        quantity=str(item.quantity),
        active=f"{item.active}",
        drift=format(item.drift, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_export_proposal_views(items: list[WeightedExportProposal]) -> list[WeightedExportProposalView]:
    views: list[WeightedExportProposalView] = []
    for item in items:
        views.append(to_weighted_export_proposal_view(item))
    return views


def sum_weighted_export_proposal_view(view: WeightedExportProposalView) -> float:
    parsed_version = int(view.version_text)
    parsed_quantity = int(view.quantity)
    parsed_drift = float(view.drift)
    return float(parsed_version) + float(parsed_quantity) + parsed_drift


@dataclass
class WeightedExportProposalReport:
    """Totals of weighted export proposals by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_weighted_export_proposal_report(
    title: str,
    items: list[WeightedExportProposal],
    clock: Clock,
) -> WeightedExportProposalReport:
    groups: dict[str, list[WeightedExportProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedExportProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return WeightedExportProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_export_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_export_proposal(score: float) -> str:
    """Names the band a weighted export proposal score falls in."""
    if score < 35.9:
        return "ok"
    if score < 53.2:
        return "elevated"
    if score < 68.0:
        return "high"
    return "minimal"


def normalize_weighted_export_proposal_code(code: str) -> str:
    """Puts a weighted export proposal code in its canonical WEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEP-"):
        return clean
    return f"WEP-{clean.replace(' ', '-')}"


def probe_weighted_export_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-export-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
