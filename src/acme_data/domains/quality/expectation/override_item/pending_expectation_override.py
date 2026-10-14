"""Pending expectation overrides: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PendingExpectationOverrideStatus(StrEnum):
    """Where a pending expectation override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingExpectationOverride:
    """A pending expectation override as the expectation team keeps it."""

    code: str
    title: str
    attempts: int
    weight: float
    starts_at: int
    archived: bool
    external_ref: str
    budget: float
    updated_at: int
    label: str
    status: PendingExpectationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExpectationOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingExpectationOverrideStatus) -> bool:
        match self.status:
            case PendingExpectationOverrideStatus.IDLE:
                match next_:
                    case PendingExpectationOverrideStatus.READY | PendingExpectationOverrideStatus.DRAINING:
                        return True
                return False
            case PendingExpectationOverrideStatus.WARMING:
                match next_:
                    case PendingExpectationOverrideStatus.READY | PendingExpectationOverrideStatus.DRAINING:
                        return True
                return False
            case PendingExpectationOverrideStatus.READY:
                match next_:
                    case PendingExpectationOverrideStatus.DRAINING:
                        return True
                return False
            case PendingExpectationOverrideStatus.DRAINING:
                match next_:
                    case PendingExpectationOverrideStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingExpectationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending expectation override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.budget * float(self.updated_at), 2)

    def copy(self) -> PendingExpectationOverride:
        return PendingExpectationOverride(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            weight=self.weight,
            starts_at=self.starts_at,
            archived=self.archived,
            external_ref=self.external_ref,
            budget=self.budget,
            updated_at=self.updated_at,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_expectation_override(code: str, title: str) -> PendingExpectationOverride:
    """Starts a pending expectation override in status idle."""
    return PendingExpectationOverride(
        code=code,
        title=title,
        attempts=0,
        weight=0.0,
        starts_at=0,
        archived=False,
        external_ref="",
        budget=0.0,
        updated_at=0,
        label="",
        status=PendingExpectationOverrideStatus.IDLE,
    )


class PendingExpectationOverrideRule(Protocol):
    """A rule a pending expectation override must pass. Check returns its problems, or none."""

    def check(self, item: PendingExpectationOverride) -> list[str]: ...


@dataclass
class PendingExpectationOverrideArchivedGuardRule:
    limit: int

    def check(self, item: PendingExpectationOverride) -> list[str]:
        if item.archived and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingExpectationOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PendingExpectationOverride) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingExpectationOverrideStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingExpectationOverride) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class PendingExpectationOverrideValidator:
    """Runs every rule of a pending expectation override."""

    rules: list[PendingExpectationOverrideRule]

    def validate(self, item: PendingExpectationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingExpectationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExpectationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_expectation_override_validator() -> PendingExpectationOverrideValidator:
    return PendingExpectationOverrideValidator(
        rules=[PendingExpectationOverrideArchivedGuardRule(limit=80), PendingExpectationOverrideAttemptsRangeRule(min=120, max=255), PendingExpectationOverrideStartsAtRangeRule(min=32, max=3600)],
    )


@dataclass
class PendingExpectationOverrideView:
    """How screens and exports show a pending expectation override."""

    code: str
    title: str
    attempts: str
    weight_text: str
    starts_at: str
    archived: str
    external_ref: str
    budget: str
    updated_at_text: str
    label_text: str
    status_label: str


def to_pending_expectation_override_view(item: PendingExpectationOverride) -> PendingExpectationOverrideView:
    return PendingExpectationOverrideView(
        code=truncate(item.code, 120),
        title=item.title,
        attempts=str(item.attempts),
        weight_text=format(item.weight, ".2f"),
        starts_at=str(item.starts_at),
        archived=f"{item.archived}",
        external_ref=truncate(item.external_ref, 120),
        budget=format(item.budget, ".2f"),
        updated_at_text=str(item.updated_at),
        label_text=truncate(item.label, 40),
        status_label=f"{item.status}".upper(),
    )


def to_pending_expectation_override_views(
    items: list[PendingExpectationOverride],
) -> list[PendingExpectationOverrideView]:
    views: list[PendingExpectationOverrideView] = []
    for item in items:
        views.append(to_pending_expectation_override_view(item))
    return views


def sum_pending_expectation_override_view(view: PendingExpectationOverrideView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_weight = float(view.weight_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_attempts) + parsed_weight + float(parsed_starts_at)


def pending_expectation_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_expectation_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_pending_expectation_override_code(code: str) -> str:
    """Puts a pending expectation override code in its canonical PEO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEO-"):
        return clean
    return f"PEO-{clean.replace(' ', '-')}"
