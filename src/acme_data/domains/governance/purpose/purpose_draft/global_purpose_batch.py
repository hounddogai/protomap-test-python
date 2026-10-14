"""Global purpose batches: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalPurposeBatchStatus(StrEnum):
    """Where a global purpose batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalPurposeBatch:
    """One global purpose batch, with what the planners need to act on it."""

    code: str
    name: str
    archived: bool
    attempts: int
    column: str
    window_days: int
    dataset_id: str
    drift: float
    attributes: dict[str, str]
    expires_at: int
    status: GlobalPurposeBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPurposeBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalPurposeBatchStatus) -> bool:
        match self.status:
            case GlobalPurposeBatchStatus.PROPOSED:
                match next_:
                    case GlobalPurposeBatchStatus.WITHDRAWN:
                        return True
                return False
            case GlobalPurposeBatchStatus.APPROVED:
                match next_:
                    case GlobalPurposeBatchStatus.WITHDRAWN:
                        return True
                return False
            case GlobalPurposeBatchStatus.REJECTED:
                match next_:
                    case GlobalPurposeBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalPurposeBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global purpose batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.drift * float(self.attempts), 2)

    def copy(self) -> GlobalPurposeBatch:
        return GlobalPurposeBatch(
            code=self.code,
            name=self.name,
            archived=self.archived,
            attempts=self.attempts,
            column=self.column,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            drift=self.drift,
            attributes=self.attributes,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_purpose_batch(code: str, name: str) -> GlobalPurposeBatch:
    """Starts a global purpose batch in status proposed."""
    return GlobalPurposeBatch(
        code=code,
        name=name,
        archived=False,
        attempts=0,
        column="",
        window_days=0,
        dataset_id="",
        drift=0.0,
        attributes={},
        expires_at=0,
        status=GlobalPurposeBatchStatus.PROPOSED,
    )


class GlobalPurposeBatchRule(Protocol):
    """A rule a global purpose batch must pass. Check returns its problems, or none."""

    def check(self, item: GlobalPurposeBatch) -> list[str]: ...


@dataclass
class GlobalPurposeBatchAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalPurposeBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class GlobalPurposeBatchExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalPurposeBatch) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalPurposeBatchDatasetIdLengthRule:
    max_length: int

    def check(self, item: GlobalPurposeBatch) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPurposeBatchNameLengthRule:
    max_length: int

    def check(self, item: GlobalPurposeBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPurposeBatchValidator:
    """Runs every rule of a global purpose batch."""

    rules: list[GlobalPurposeBatchRule]

    def validate(self, item: GlobalPurposeBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalPurposeBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalPurposeBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_purpose_batch_validator() -> GlobalPurposeBatchValidator:
    return GlobalPurposeBatchValidator(
        rules=[GlobalPurposeBatchAllowedNameRule(allowed=["regional", "tiered", "rolling"]), GlobalPurposeBatchExpiresAtRangeRule(min=80, max=255), GlobalPurposeBatchDatasetIdLengthRule(max_length=255), GlobalPurposeBatchNameLengthRule(max_length=120)],
    )


@dataclass
class GlobalPurposeBatchView:
    """How screens and exports show a global purpose batch."""

    code: str
    name: str
    archived_text: str
    attempts_text: str
    column: str
    window_days: str
    dataset_id: str
    drift: str
    expires_at: str
    status_label: str


def to_global_purpose_batch_view(item: GlobalPurposeBatch) -> GlobalPurposeBatchView:
    return GlobalPurposeBatchView(
        code=item.code,
        name=truncate(item.name, 80),
        archived_text=f"{item.archived}",
        attempts_text=str(item.attempts),
        column=item.column,
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        drift=format(item.drift, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_purpose_batch_views(items: list[GlobalPurposeBatch]) -> list[GlobalPurposeBatchView]:
    views: list[GlobalPurposeBatchView] = []
    for item in items:
        views.append(to_global_purpose_batch_view(item))
    return views


def sum_global_purpose_batch_view(view: GlobalPurposeBatchView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift)
    return float(parsed_attempts) + float(parsed_window_days) + parsed_drift


def global_purpose_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_purpose_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-purpose-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_purpose_batch(score: float) -> str:
    """Names the band a global purpose batch score falls in."""
    if score < 5.5:
        return "low"
    if score < 52.0:
        return "minimal"
    if score < 67.5:
        return "medium"
    if score < 95.5:
        return "elevated"
    return "high"
