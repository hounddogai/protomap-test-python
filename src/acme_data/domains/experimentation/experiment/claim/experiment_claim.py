"""Experiment claims: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentClaimStatus(StrEnum):
    """Where a experiment claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExperimentClaim:
    """A experiment claim. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    version: int
    timezone: str
    budget: float
    status: ExperimentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExperimentClaimStatus) -> bool:
        match self.status:
            case ExperimentClaimStatus.IDLE:
                match next_:
                    case ExperimentClaimStatus.DRAINING:
                        return True
                return False
            case ExperimentClaimStatus.WARMING:
                match next_:
                    case ExperimentClaimStatus.READY:
                        return True
                return False
            case ExperimentClaimStatus.READY:
                return next_ == ExperimentClaimStatus.DRAINING
            case ExperimentClaimStatus.DRAINING:
                match next_:
                    case ExperimentClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(float(self.version) * self.budget, 2)

    def copy(self) -> ExperimentClaim:
        return ExperimentClaim(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            version=self.version,
            timezone=self.timezone,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_claim(code: str, label: str) -> ExperimentClaim:
    """Starts a experiment claim in status idle."""
    return ExperimentClaim(
        code=code,
        label=label,
        contact_email="",
        version=0,
        timezone="",
        budget=0.0,
        status=ExperimentClaimStatus.IDLE,
    )


class ExperimentClaimRule(Protocol):
    """A rule a experiment claim must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentClaim) -> list[str]: ...


@dataclass
class ExperimentClaimContactEmailLengthRule:
    max_length: int

    def check(self, item: ExperimentClaim) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentClaimCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentClaimCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentClaimRequiredLabelRule:
    message: str

    def check(self, item: ExperimentClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentClaimValidator:
    """Runs every rule of a experiment claim."""

    rules: list[ExperimentClaimRule]

    def validate(self, item: ExperimentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_claim_validator() -> ExperimentClaimValidator:
    return ExperimentClaimValidator(
        rules=[ExperimentClaimContactEmailLengthRule(max_length=3600), ExperimentClaimCodeLengthRule(max_length=120), ExperimentClaimCodePrefixRule(prefix="Q"), ExperimentClaimRequiredLabelRule(message="experiment claim needs this field")],
    )


@dataclass
class ExperimentClaimView:
    """How screens and exports show a experiment claim."""

    code_text: str
    label_text: str
    contact_email: str
    version: str
    timezone: str
    budget: str
    status_label: str


def to_experiment_claim_view(item: ExperimentClaim) -> ExperimentClaimView:
    return ExperimentClaimView(
        code_text=item.code,
        label_text=item.label,
        contact_email=truncate(item.contact_email, 40),
        version=str(item.version),
        timezone=item.timezone,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_claim_views(items: list[ExperimentClaim]) -> list[ExperimentClaimView]:
    views: list[ExperimentClaimView] = []
    for item in items:
        views.append(to_experiment_claim_view(item))
    return views


def sum_experiment_claim_view(view: ExperimentClaimView) -> float:
    parsed_version = int(view.version)
    parsed_budget = float(view.budget)
    return float(parsed_version) + parsed_budget


@dataclass
class ExperimentClaimReport:
    """Totals of experiment claims by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_experiment_claim_report(title: str, items: list[ExperimentClaim], clock: Clock) -> ExperimentClaimReport:
    groups: dict[str, list[ExperimentClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ExperimentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_experiment_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def experiment_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
