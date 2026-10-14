"""Cursor policies: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CursorPolicyStatus(StrEnum):
    """Where a cursor policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorPolicy:
    """The record of a cursor policy and its current status."""

    code: str
    label: str
    model_id: str
    tags: list[str]
    margin: float
    status: CursorPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorPolicyStatus) -> bool:
        match self.status:
            case CursorPolicyStatus.CREATED:
                match next_:
                    case CursorPolicyStatus.VALIDATED | CursorPolicyStatus.PUBLISHED:
                        return True
                return False
            case CursorPolicyStatus.VALIDATED:
                return next_ == CursorPolicyStatus.PUBLISHED
            case CursorPolicyStatus.PUBLISHED:
                return next_ == CursorPolicyStatus.RETIRED
        return False

    def move_to(self, next_: CursorPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> CursorPolicy:
        return CursorPolicy(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            tags=self.tags,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cursor_policy(code: str, label: str) -> CursorPolicy:
    """Starts a cursor policy in status created."""
    return CursorPolicy(code=code, label=label, model_id="", tags=[], margin=0.0, status=CursorPolicyStatus.CREATED)


class CursorPolicyRule(Protocol):
    """A rule a cursor policy must pass. Check returns its problems, or none."""

    def check(self, item: CursorPolicy) -> list[str]: ...


@dataclass
class CursorPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: CursorPolicy) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorPolicyCodePrefixRule:
    prefix: str

    def check(self, item: CursorPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorPolicyRequiredCodeRule:
    message: str

    def check(self, item: CursorPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorPolicyCodeLengthRule:
    max_length: int

    def check(self, item: CursorPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorPolicyValidator:
    """Runs every rule of a cursor policy."""

    rules: list[CursorPolicyRule]

    def validate(self, item: CursorPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_policy_validator() -> CursorPolicyValidator:
    return CursorPolicyValidator(
        rules=[CursorPolicyMarginRangeRule(min=9.7, max=1885.2), CursorPolicyCodePrefixRule(prefix="OPS"), CursorPolicyRequiredCodeRule(message="cursor policy needs an entry"), CursorPolicyCodeLengthRule(max_length=86400)],
    )


@dataclass
class CursorPolicyView:
    """How screens and exports show a cursor policy."""

    code: str
    label_text: str
    model_id: str
    margin: str
    status_label: str


def to_cursor_policy_view(item: CursorPolicy) -> CursorPolicyView:
    return CursorPolicyView(
        code=truncate(item.code, 80),
        label_text=item.label,
        model_id=item.model_id,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_policy_views(items: list[CursorPolicy]) -> list[CursorPolicyView]:
    views: list[CursorPolicyView] = []
    for item in items:
        views.append(to_cursor_policy_view(item))
    return views


def sum_cursor_policy_view(view: CursorPolicyView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


def cursor_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cursor_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30653.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30653.0:
            break
        spent += amount
        accepted += 1
    return accepted
