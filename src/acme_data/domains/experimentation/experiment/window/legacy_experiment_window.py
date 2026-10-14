"""Legacy experiment windows: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyExperimentWindowStatus(StrEnum):
    """Where a legacy experiment window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyExperimentWindow:
    """One legacy experiment window, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    ratio: float
    attempts: int
    created_at: int
    category: str
    schema_version: int
    owner_team: str
    discount: float
    status: LegacyExperimentWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExperimentWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyExperimentWindowStatus) -> bool:
        match self.status:
            case LegacyExperimentWindowStatus.CREATED:
                match next_:
                    case LegacyExperimentWindowStatus.PUBLISHED:
                        return True
                return False
            case LegacyExperimentWindowStatus.VALIDATED:
                return next_ == LegacyExperimentWindowStatus.PUBLISHED or next_ == LegacyExperimentWindowStatus.RETIRED
            case LegacyExperimentWindowStatus.PUBLISHED:
                return next_ == LegacyExperimentWindowStatus.RETIRED
        return False

    def move_to(self, next_: LegacyExperimentWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy experiment window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'legacy experiment window'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.ratio + float(self.schema_version), 2)

    def copy(self) -> LegacyExperimentWindow:
        return LegacyExperimentWindow(
            code=self.code,
            label=self.label,
            title=self.title,
            ratio=self.ratio,
            attempts=self.attempts,
            created_at=self.created_at,
            category=self.category,
            schema_version=self.schema_version,
            owner_team=self.owner_team,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_experiment_window(code: str, label: str) -> LegacyExperimentWindow:
    """Starts a legacy experiment window in status created."""
    return LegacyExperimentWindow(
        code=code,
        label=label,
        title="",
        ratio=0.0,
        attempts=0,
        created_at=0,
        category="",
        schema_version=0,
        owner_team="",
        discount=0.0,
        status=LegacyExperimentWindowStatus.CREATED,
    )


class LegacyExperimentWindowRule(Protocol):
    """A rule a legacy experiment window must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExperimentWindow) -> list[str]: ...


@dataclass
class LegacyExperimentWindowRequiredTitleRule:
    message: str

    def check(self, item: LegacyExperimentWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExperimentWindowCategoryLengthRule:
    max_length: int

    def check(self, item: LegacyExperimentWindow) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExperimentWindowCodeLengthRule:
    max_length: int

    def check(self, item: LegacyExperimentWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExperimentWindowCodePrefixRule:
    prefix: str

    def check(self, item: LegacyExperimentWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyExperimentWindowRequiredCodeRule:
    message: str

    def check(self, item: LegacyExperimentWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExperimentWindowValidator:
    """Runs every rule of a legacy experiment window."""

    rules: list[LegacyExperimentWindowRule]

    def validate(self, item: LegacyExperimentWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExperimentWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExperimentWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_experiment_window_validator() -> LegacyExperimentWindowValidator:
    return LegacyExperimentWindowValidator(
        rules=[LegacyExperimentWindowRequiredTitleRule(message="legacy experiment window needs this field"), LegacyExperimentWindowCategoryLengthRule(max_length=255), LegacyExperimentWindowCodeLengthRule(max_length=32), LegacyExperimentWindowCodePrefixRule(prefix="X"), LegacyExperimentWindowRequiredCodeRule(message="legacy experiment window needs an entry")],
    )


@dataclass
class LegacyExperimentWindowView:
    """How screens and exports show a legacy experiment window."""

    code: str
    label: str
    title: str
    ratio: str
    attempts_text: str
    created_at_text: str
    category_text: str
    schema_version_text: str
    owner_team: str
    discount: str
    status_label: str


def to_legacy_experiment_window_view(item: LegacyExperimentWindow) -> LegacyExperimentWindowView:
    return LegacyExperimentWindowView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 64),
        title=truncate(item.title, 120),
        ratio=format(item.ratio, ".2f"),
        attempts_text=str(item.attempts),
        created_at_text=str(item.created_at),
        category_text=item.category,
        schema_version_text=str(item.schema_version),
        owner_team=item.owner_team,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_experiment_window_views(items: list[LegacyExperimentWindow]) -> list[LegacyExperimentWindowView]:
    views: list[LegacyExperimentWindowView] = []
    for item in items:
        views.append(to_legacy_experiment_window_view(item))
    return views


def sum_legacy_experiment_window_view(view: LegacyExperimentWindowView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_attempts = int(view.attempts_text)
    parsed_created_at = int(view.created_at_text)
    return parsed_ratio + float(parsed_attempts) + float(parsed_created_at)


def probe_legacy_experiment_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-experiment-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_experiment_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_legacy_experiment_window(score: float) -> str:
    """Names the band a legacy experiment window score falls in."""
    if score < 4.4:
        return "low"
    if score < 87.2:
        return "high"
    return "ok"
