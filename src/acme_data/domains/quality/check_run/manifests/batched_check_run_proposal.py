"""Batched check run proposals: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class BatchedCheckRunProposalStatus(StrEnum):
    """Where a batched check run proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedCheckRunProposal:
    """One batched check run proposal, with what the planners need to act on it."""

    code: str
    title: str
    grace_days: int
    unit: str
    batch_size: int
    updated_at: int
    revision: int
    limit: int
    channel: str
    summary: str
    status: BatchedCheckRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCheckRunProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedCheckRunProposalStatus) -> bool:
        match self.status:
            case BatchedCheckRunProposalStatus.PLANNED:
                return next_ == BatchedCheckRunProposalStatus.IN_PROGRESS or next_ == BatchedCheckRunProposalStatus.CANCELLED
            case BatchedCheckRunProposalStatus.SCHEDULED:
                return next_ == BatchedCheckRunProposalStatus.COMPLETED or next_ == BatchedCheckRunProposalStatus.CANCELLED
            case BatchedCheckRunProposalStatus.IN_PROGRESS:
                match next_:
                    case BatchedCheckRunProposalStatus.CANCELLED:
                        return True
                return False
            case BatchedCheckRunProposalStatus.COMPLETED:
                match next_:
                    case BatchedCheckRunProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedCheckRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched check run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.updated_at) + float(self.limit), 2)

    def copy(self) -> BatchedCheckRunProposal:
        return BatchedCheckRunProposal(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            unit=self.unit,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            revision=self.revision,
            limit=self.limit,
            channel=self.channel,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_check_run_proposal(code: str, title: str) -> BatchedCheckRunProposal:
    """Starts a batched check run proposal in status planned."""
    return BatchedCheckRunProposal(
        code=code,
        title=title,
        grace_days=0,
        unit="",
        batch_size=0,
        updated_at=0,
        revision=0,
        limit=0,
        channel="",
        summary="",
        status=BatchedCheckRunProposalStatus.PLANNED,
    )


class BatchedCheckRunProposalRule(Protocol):
    """A rule a batched check run proposal must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCheckRunProposal) -> list[str]: ...


@dataclass
class BatchedCheckRunProposalRequiredUnitRule:
    message: str

    def check(self, item: BatchedCheckRunProposal) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCheckRunProposalCodeLengthRule:
    max_length: int

    def check(self, item: BatchedCheckRunProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCheckRunProposalBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BatchedCheckRunProposal) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BatchedCheckRunProposalRequiredTitleRule:
    message: str

    def check(self, item: BatchedCheckRunProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCheckRunProposalValidator:
    """Runs every rule of a batched check run proposal."""

    rules: list[BatchedCheckRunProposalRule]

    def validate(self, item: BatchedCheckRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedCheckRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCheckRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_check_run_proposal_validator() -> BatchedCheckRunProposalValidator:
    return BatchedCheckRunProposalValidator(
        rules=[BatchedCheckRunProposalRequiredUnitRule(message="batched check run proposal needs this field"), BatchedCheckRunProposalCodeLengthRule(max_length=80), BatchedCheckRunProposalBatchSizeRangeRule(min=32, max=3600), BatchedCheckRunProposalRequiredTitleRule(message="batched check run proposal needs an entry")],
    )


@dataclass
class BatchedCheckRunProposalView:
    """How screens and exports show a batched check run proposal."""

    code: str
    title_text: str
    grace_days: str
    unit: str
    batch_size: str
    updated_at: str
    revision_text: str
    limit: str
    channel: str
    summary_text: str
    status_label: str


def to_batched_check_run_proposal_view(item: BatchedCheckRunProposal) -> BatchedCheckRunProposalView:
    return BatchedCheckRunProposalView(
        code=item.code,
        title_text=item.title,
        grace_days=str(item.grace_days),
        unit=truncate(item.unit, 80),
        batch_size=str(item.batch_size),
        updated_at=str(item.updated_at),
        revision_text=str(item.revision),
        limit=str(item.limit),
        channel=item.channel,
        summary_text=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_batched_check_run_proposal_views(items: list[BatchedCheckRunProposal]) -> list[BatchedCheckRunProposalView]:
    views: list[BatchedCheckRunProposalView] = []
    for item in items:
        views.append(to_batched_check_run_proposal_view(item))
    return views


def sum_batched_check_run_proposal_view(view: BatchedCheckRunProposalView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_batch_size = int(view.batch_size)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_grace_days) + float(parsed_batch_size) + float(parsed_updated_at)


def classify_batched_check_run_proposal(score: float) -> str:
    """Names the band a batched check run proposal score falls in."""
    if score < 17.3:
        return "watch"
    if score < 25.8:
        return "high"
    return "low"


def batched_check_run_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def batched_check_run_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_check_run_proposal_code(code: str) -> str:
    """Puts a batched check run proposal code in its canonical BCRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCRP-"):
        return clean
    return f"BCRP-{clean.replace(' ', '-')}"
