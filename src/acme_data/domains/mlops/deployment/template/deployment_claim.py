"""Deployment claims: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.mlops.training_run.targets.training_run_mapping import TrainingRunMapping
from acme_data.domains.mlops.training_run.targets.training_run_target import training_run_target_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentClaimStatus(StrEnum):
    """Where a deployment claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentClaim:
    """One deployment claim, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    bytes_scanned: int
    name: str
    budget: float
    approved: bool
    external_ref: str
    owner_team: str
    schema_version: int
    status: DeploymentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentClaimStatus) -> bool:
        match self.status:
            case DeploymentClaimStatus.PLANNED:
                match next_:
                    case DeploymentClaimStatus.SCHEDULED | DeploymentClaimStatus.COMPLETED:
                        return True
                return False
            case DeploymentClaimStatus.SCHEDULED:
                return next_ == DeploymentClaimStatus.IN_PROGRESS or next_ == DeploymentClaimStatus.COMPLETED
            case DeploymentClaimStatus.IN_PROGRESS:
                return next_ == DeploymentClaimStatus.COMPLETED or next_ == DeploymentClaimStatus.CANCELLED
            case DeploymentClaimStatus.COMPLETED:
                match next_:
                    case DeploymentClaimStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(float(self.schema_version) + self.ceiling, 2)

    def copy(self) -> DeploymentClaim:
        return DeploymentClaim(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            budget=self.budget,
            approved=self.approved,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_deployment_claim(code: str, label: str) -> DeploymentClaim:
    """Starts a deployment claim in status planned."""
    return DeploymentClaim(
        code=code,
        label=label,
        ceiling=0.0,
        bytes_scanned=0,
        name="",
        budget=0.0,
        approved=False,
        external_ref="",
        owner_team="",
        schema_version=0,
        status=DeploymentClaimStatus.PLANNED,
    )


@dataclass
class DeploymentClaimView:
    """How screens and exports show a deployment claim."""

    code: str
    label_text: str
    ceiling_text: str
    bytes_scanned: str
    name: str
    budget: str
    approved: str
    external_ref_text: str
    owner_team: str
    schema_version_text: str
    status_label: str


def to_deployment_claim_view(item: DeploymentClaim) -> DeploymentClaimView:
    return DeploymentClaimView(
        code=item.code,
        label_text=item.label,
        ceiling_text=format(item.ceiling, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        name=item.name,
        budget=format(item.budget, ".2f"),
        approved=f"{item.approved}",
        external_ref_text=item.external_ref,
        owner_team=item.owner_team,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_claim_views(items: list[DeploymentClaim]) -> list[DeploymentClaimView]:
    views: list[DeploymentClaimView] = []
    for item in items:
        views.append(to_deployment_claim_view(item))
    return views


def sum_deployment_claim_view(view: DeploymentClaimView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_budget = float(view.budget)
    return parsed_ceiling + float(parsed_bytes_scanned) + parsed_budget


@dataclass
class DeploymentClaimReport:
    """Totals of deployment claims by owner team."""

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


def build_deployment_claim_report(title: str, items: list[DeploymentClaim], clock: Clock) -> DeploymentClaimReport:
    groups: dict[str, list[DeploymentClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return DeploymentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_deployment_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def deployment_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_training_run_mappings_for_claim(items: list[TrainingRunMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_deployment_claims_from_mapping(items: list[TrainingRunMapping]) -> list[DeploymentClaim]:
    out: list[DeploymentClaim] = []
    for item in items:
        derived = new_deployment_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_deployment_claim(item: DeploymentClaim) -> str:
    return training_run_target_bucket(item.adjusted_total())
