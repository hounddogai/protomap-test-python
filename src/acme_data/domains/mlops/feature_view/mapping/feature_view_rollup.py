"""Feature view rollups: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class FeatureViewRollupStatus(StrEnum):
    """Where a feature view rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FeatureViewRollup:
    """A feature view rollup. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    archived: bool
    label: str
    version: int
    dataset_id: str
    expires_at: int
    description: str
    budget: float
    visible: bool
    status: FeatureViewRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewRollupStatus) -> bool:
        match self.status:
            case FeatureViewRollupStatus.CREATED:
                return next_ == FeatureViewRollupStatus.RETIRED
            case FeatureViewRollupStatus.VALIDATED:
                match next_:
                    case FeatureViewRollupStatus.PUBLISHED | FeatureViewRollupStatus.RETIRED:
                        return True
                return False
            case FeatureViewRollupStatus.PUBLISHED:
                return next_ == FeatureViewRollupStatus.RETIRED
        return False

    def move_to(self, next_: FeatureViewRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_exposure(self) -> float:
        return round(float(self.expires_at) - self.budget, 2)

    def copy(self) -> FeatureViewRollup:
        return FeatureViewRollup(
            code=self.code,
            title=self.title,
            score=self.score,
            archived=self.archived,
            label=self.label,
            version=self.version,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            description=self.description,
            budget=self.budget,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_rollup(code: str, title: str) -> FeatureViewRollup:
    """Starts a feature view rollup in status created."""
    return FeatureViewRollup(
        code=code,
        title=title,
        score=0.0,
        archived=False,
        label="",
        version=0,
        dataset_id="",
        expires_at=0,
        description="",
        budget=0.0,
        visible=False,
        status=FeatureViewRollupStatus.CREATED,
    )


class FeatureViewRollupRule(Protocol):
    """A rule a feature view rollup must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewRollup) -> list[str]: ...


@dataclass
class FeatureViewRollupExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewRollup) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FeatureViewRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class FeatureViewRollupVersionRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewRollup) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewRollupCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewRollupValidator:
    """Runs every rule of a feature view rollup."""

    rules: list[FeatureViewRollupRule]

    def validate(self, item: FeatureViewRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_rollup_validator() -> FeatureViewRollupValidator:
    return FeatureViewRollupValidator(
        rules=[FeatureViewRollupExpiresAtRangeRule(min=80, max=255), FeatureViewRollupAllowedCodeRule(allowed=["capped", "scheduled", "weighted"]), FeatureViewRollupVersionRangeRule(min=255, max=3600), FeatureViewRollupCodePrefixRule(prefix="Q")],
    )


@dataclass
class FeatureViewRollupView:
    """How screens and exports show a feature view rollup."""

    code: str
    title_text: str
    score_text: str
    archived_text: str
    label: str
    version_text: str
    dataset_id_text: str
    expires_at: str
    description: str
    budget: str
    visible: str
    status_label: str


def to_feature_view_rollup_view(item: FeatureViewRollup) -> FeatureViewRollupView:
    return FeatureViewRollupView(
        code=item.code,
        title_text=truncate(item.title, 40),
        score_text=format(item.score, ".2f"),
        archived_text=f"{item.archived}",
        label=item.label,
        version_text=str(item.version),
        dataset_id_text=item.dataset_id,
        expires_at=str(item.expires_at),
        description=item.description,
        budget=format(item.budget, ".2f"),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_rollup_views(items: list[FeatureViewRollup]) -> list[FeatureViewRollupView]:
    views: list[FeatureViewRollupView] = []
    for item in items:
        views.append(to_feature_view_rollup_view(item))
    return views


def sum_feature_view_rollup_view(view: FeatureViewRollupView) -> float:
    parsed_score = float(view.score_text)
    parsed_version = int(view.version_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_score + float(parsed_version) + float(parsed_expires_at)


def feature_view_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2431.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2431.0:
            break
        spent += amount
        accepted += 1
    return accepted


def feature_view_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_feature_view_rollup_code(code: str) -> str:
    """Puts a feature view rollup code in its canonical FVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVR-"):
        return clean
    return f"FVR-{clean.replace(' ', '-')}"


def feature_view_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
