"""Seasonal analysis checkpoints: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class SeasonalAnalysisCheckpointStatus(StrEnum):
    """Where a seasonal analysis checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalAnalysisCheckpoint:
    """A seasonal analysis checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    feature_name: str
    grace_days: int
    drift: float
    owner_id: str
    unit: str
    country: str
    status: SeasonalAnalysisCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAnalysisCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAnalysisCheckpointStatus) -> bool:
        match self.status:
            case SeasonalAnalysisCheckpointStatus.DRAFT:
                match next_:
                    case SeasonalAnalysisCheckpointStatus.SUSPENDED | SeasonalAnalysisCheckpointStatus.CLOSED:
                        return True
                return False
            case SeasonalAnalysisCheckpointStatus.PENDING:
                return next_ == SeasonalAnalysisCheckpointStatus.SUSPENDED
            case SeasonalAnalysisCheckpointStatus.ACTIVE:
                match next_:
                    case SeasonalAnalysisCheckpointStatus.SUSPENDED | SeasonalAnalysisCheckpointStatus.CLOSED:
                        return True
                return False
            case SeasonalAnalysisCheckpointStatus.SUSPENDED:
                match next_:
                    case SeasonalAnalysisCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalAnalysisCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal analysis checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_load(self) -> float:
        return round(float(self.grace_days) + self.drift, 2)

    def copy(self) -> SeasonalAnalysisCheckpoint:
        return SeasonalAnalysisCheckpoint(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            grace_days=self.grace_days,
            drift=self.drift,
            owner_id=self.owner_id,
            unit=self.unit,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_analysis_checkpoint(code: str, title: str) -> SeasonalAnalysisCheckpoint:
    """Starts a seasonal analysis checkpoint in status draft."""
    return SeasonalAnalysisCheckpoint(
        code=code,
        title=title,
        feature_name="",
        grace_days=0,
        drift=0.0,
        owner_id="",
        unit="",
        country="",
        status=SeasonalAnalysisCheckpointStatus.DRAFT,
    )


class SeasonalAnalysisCheckpointRule(Protocol):
    """A rule a seasonal analysis checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAnalysisCheckpoint) -> list[str]: ...


@dataclass
class SeasonalAnalysisCheckpointAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: SeasonalAnalysisCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is missing"]
        return []


@dataclass
class SeasonalAnalysisCheckpointRequiredOwnerIdRule:
    message: str

    def check(self, item: SeasonalAnalysisCheckpoint) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAnalysisCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalAnalysisCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAnalysisCheckpointFeatureNameLengthRule:
    max_length: int

    def check(self, item: SeasonalAnalysisCheckpoint) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAnalysisCheckpointOwnerIdLengthRule:
    max_length: int

    def check(self, item: SeasonalAnalysisCheckpoint) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAnalysisCheckpointRequiredFeatureNameRule:
    message: str

    def check(self, item: SeasonalAnalysisCheckpoint) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAnalysisCheckpointValidator:
    """Runs every rule of a seasonal analysis checkpoint."""

    rules: list[SeasonalAnalysisCheckpointRule]

    def validate(self, item: SeasonalAnalysisCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalAnalysisCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAnalysisCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_analysis_checkpoint_validator() -> SeasonalAnalysisCheckpointValidator:
    return SeasonalAnalysisCheckpointValidator(
        rules=[SeasonalAnalysisCheckpointAllowedOwnerIdRule(allowed=["rolling", "tiered", "seasonal"]), SeasonalAnalysisCheckpointRequiredOwnerIdRule(message="seasonal analysis checkpoint needs an entry"), SeasonalAnalysisCheckpointTitleLengthRule(max_length=255), SeasonalAnalysisCheckpointFeatureNameLengthRule(max_length=86400), SeasonalAnalysisCheckpointOwnerIdLengthRule(max_length=16), SeasonalAnalysisCheckpointRequiredFeatureNameRule(message="seasonal analysis checkpoint needs a value")],
    )


def classify_seasonal_analysis_checkpoint(score: float) -> str:
    """Names the band a seasonal analysis checkpoint score falls in."""
    if score < 56.4:
        return "high"
    if score < 70.8:
        return "watch"
    return "minimal"


def seasonal_analysis_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32080.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32080.0:
            break
        spent += amount
        accepted += 1
    return accepted
