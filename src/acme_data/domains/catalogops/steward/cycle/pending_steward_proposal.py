"""Pending steward proposals: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.batched_classification_metric import (
    classify_batched_classification_metric,
)
from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.fallback_classification_checkpoint import (
    FallbackClassificationCheckpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingStewardProposalStatus(StrEnum):
    """Where a pending steward proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingStewardProposal:
    """One pending steward proposal, with what the planners need to act on it."""

    code: str
    label: str
    null_ratio: float
    amount: float
    sequence: int
    reviewer: str
    status: PendingStewardProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStewardProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingStewardProposalStatus) -> bool:
        match self.status:
            case PendingStewardProposalStatus.REQUESTED:
                return next_ == PendingStewardProposalStatus.GRANTED or next_ == PendingStewardProposalStatus.REVOKED
            case PendingStewardProposalStatus.GRANTED:
                match next_:
                    case PendingStewardProposalStatus.REVOKED | PendingStewardProposalStatus.EXPIRED:
                        return True
                return False
            case PendingStewardProposalStatus.REVOKED:
                return next_ == PendingStewardProposalStatus.EXPIRED
        return False

    def move_to(self, next_: PendingStewardProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending steward proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.sequence) * self.amount, 2)

    def copy(self) -> PendingStewardProposal:
        return PendingStewardProposal(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            amount=self.amount,
            sequence=self.sequence,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_steward_proposal(code: str, label: str) -> PendingStewardProposal:
    """Starts a pending steward proposal in status requested."""
    return PendingStewardProposal(
        code=code,
        label=label,
        null_ratio=0.0,
        amount=0.0,
        sequence=0,
        reviewer="",
        status=PendingStewardProposalStatus.REQUESTED,
    )


@dataclass
class PendingStewardProposalView:
    """How screens and exports show a pending steward proposal."""

    code: str
    label: str
    null_ratio: str
    amount_text: str
    sequence: str
    reviewer: str
    status_label: str


def to_pending_steward_proposal_view(item: PendingStewardProposal) -> PendingStewardProposalView:
    return PendingStewardProposalView(
        code=item.code,
        label=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        amount_text=format(item.amount, ".2f"),
        sequence=str(item.sequence),
        reviewer=truncate(item.reviewer, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_steward_proposal_views(items: list[PendingStewardProposal]) -> list[PendingStewardProposalView]:
    views: list[PendingStewardProposalView] = []
    for item in items:
        views.append(to_pending_steward_proposal_view(item))
    return views


def sum_pending_steward_proposal_view(view: PendingStewardProposalView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_amount = float(view.amount_text)
    parsed_sequence = int(view.sequence)
    return parsed_null_ratio + parsed_amount + float(parsed_sequence)


@dataclass
class PendingStewardProposalReport:
    """Totals of pending steward proposals by label."""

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


def build_pending_steward_proposal_report(
    title: str,
    items: list[PendingStewardProposal],
    clock: Clock,
) -> PendingStewardProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingStewardProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_steward_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-steward-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_steward_proposal_code(code: str) -> str:
    """Puts a pending steward proposal code in its canonical PSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSP-"):
        return clean
    return f"PSP-{clean.replace(' ', '-')}"


def merge_pending_steward_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_steward_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_classification_checkpoints_for_proposal(
    items: list[FallbackClassificationCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_pending_steward_proposals_from_checkpoint(
    items: list[FallbackClassificationCheckpoint],
) -> list[PendingStewardProposal]:
    out: list[PendingStewardProposal] = []
    for item in items:
        derived = new_pending_steward_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_pending_steward_proposal(item: PendingStewardProposal) -> str:
    return classify_batched_classification_metric(item.projected_load())
