"""Connector scores: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.review.batched_sync_run_checkpoint import BatchedSyncRunCheckpoint
from acme_data.domains.ingestion.sync_run.review.sync_run_review import classify_sync_run_review
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ConnectorScoreStatus(StrEnum):
    """Where a connector score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConnectorScore:
    """A connector score. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    column: str
    limit: int
    maximum: float
    status: ConnectorScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConnectorScoreStatus) -> bool:
        match self.status:
            case ConnectorScoreStatus.OPEN:
                return next_ == ConnectorScoreStatus.IN_REVIEW
            case ConnectorScoreStatus.IN_REVIEW:
                match next_:
                    case ConnectorScoreStatus.RESOLVED | ConnectorScoreStatus.ARCHIVED:
                        return True
                return False
            case ConnectorScoreStatus.RESOLVED:
                match next_:
                    case ConnectorScoreStatus.REOPENED | ConnectorScoreStatus.ARCHIVED:
                        return True
                return False
            case ConnectorScoreStatus.REOPENED:
                return next_ == ConnectorScoreStatus.ARCHIVED
        return False

    def move_to(self, next_: ConnectorScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.maximum + float(self.limit), 2)

    def copy(self) -> ConnectorScore:
        return ConnectorScore(
            code=self.code,
            name=self.name,
            approved=self.approved,
            column=self.column,
            limit=self.limit,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_score(code: str, name: str) -> ConnectorScore:
    """Starts a connector score in status open."""
    return ConnectorScore(
        code=code,
        name=name,
        approved=False,
        column="",
        limit=0,
        maximum=0.0,
        status=ConnectorScoreStatus.OPEN,
    )


class ConnectorScoreRule(Protocol):
    """A rule a connector score must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorScore) -> list[str]: ...


@dataclass
class ConnectorScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConnectorScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ConnectorScoreApprovedGuardRule:
    limit: int

    def check(self, item: ConnectorScore) -> list[str]:
        if item.approved and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while approved"]
        return []


@dataclass
class ConnectorScoreLimitRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorScore) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorScoreCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorScoreNameLengthRule:
    max_length: int

    def check(self, item: ConnectorScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorScoreValidator:
    """Runs every rule of a connector score."""

    rules: list[ConnectorScoreRule]

    def validate(self, item: ConnectorScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_score_validator() -> ConnectorScoreValidator:
    return ConnectorScoreValidator(
        rules=[ConnectorScoreAllowedCodeRule(allowed=[]), ConnectorScoreApprovedGuardRule(limit=255), ConnectorScoreLimitRangeRule(min=80, max=86400), ConnectorScoreCodeLengthRule(max_length=255), ConnectorScoreNameLengthRule(max_length=1000)],
    )


def connector_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def connector_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_connector_score_code(code: str) -> str:
    """Puts a connector score code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def summarize_batched_sync_run_checkpoints_for_score(items: list[BatchedSyncRunCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_connector_scores_from_checkpoint(items: list[BatchedSyncRunCheckpoint]) -> list[ConnectorScore]:
    out: list[ConnectorScore] = []
    for item in items:
        derived = new_connector_score(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_connector_score(item: ConnectorScore) -> str:
    return classify_sync_run_review(item.net_volume())
