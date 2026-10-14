"""Legacy cursor scores: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class LegacyCursorScoreStatus(StrEnum):
    """Where a legacy cursor score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyCursorScore:
    """The record of a legacy cursor score and its current status."""

    code: str
    label: str
    contact_email: str
    name: str
    visible: bool
    null_ratio: float
    owner_team: str
    row_count: int
    status: LegacyCursorScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCursorScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyCursorScoreStatus) -> bool:
        match self.status:
            case LegacyCursorScoreStatus.DRAFT:
                match next_:
                    case LegacyCursorScoreStatus.PENDING | LegacyCursorScoreStatus.CLOSED:
                        return True
                return False
            case LegacyCursorScoreStatus.PENDING:
                match next_:
                    case LegacyCursorScoreStatus.ACTIVE | LegacyCursorScoreStatus.CLOSED:
                        return True
                return False
            case LegacyCursorScoreStatus.ACTIVE:
                return next_ == LegacyCursorScoreStatus.SUSPENDED or next_ == LegacyCursorScoreStatus.CLOSED
            case LegacyCursorScoreStatus.SUSPENDED:
                return next_ == LegacyCursorScoreStatus.CLOSED
        return False

    def move_to(self, next_: LegacyCursorScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cursor score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy cursor score'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.row_count) * self.null_ratio, 2)

    def copy(self) -> LegacyCursorScore:
        return LegacyCursorScore(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            name=self.name,
            visible=self.visible,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_cursor_score(code: str, label: str) -> LegacyCursorScore:
    """Starts a legacy cursor score in status draft."""
    return LegacyCursorScore(
        code=code,
        label=label,
        contact_email="",
        name="",
        visible=False,
        null_ratio=0.0,
        owner_team="",
        row_count=0,
        status=LegacyCursorScoreStatus.DRAFT,
    )


class LegacyCursorScoreRule(Protocol):
    """A rule a legacy cursor score must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCursorScore) -> list[str]: ...


@dataclass
class LegacyCursorScoreRequiredContactEmailRule:
    message: str

    def check(self, item: LegacyCursorScore) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCursorScoreRequiredCodeRule:
    message: str

    def check(self, item: LegacyCursorScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCursorScoreCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCursorScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCursorScoreVisibleGuardRule:
    limit: float

    def check(self, item: LegacyCursorScore) -> list[str]:
        if item.visible and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class LegacyCursorScoreRequiredNameRule:
    message: str

    def check(self, item: LegacyCursorScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCursorScoreLabelLengthRule:
    max_length: int

    def check(self, item: LegacyCursorScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCursorScoreValidator:
    """Runs every rule of a legacy cursor score."""

    rules: list[LegacyCursorScoreRule]

    def validate(self, item: LegacyCursorScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCursorScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCursorScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cursor_score_validator() -> LegacyCursorScoreValidator:
    return LegacyCursorScoreValidator(
        rules=[LegacyCursorScoreRequiredContactEmailRule(message="legacy cursor score needs a value"), LegacyCursorScoreRequiredCodeRule(message="legacy cursor score needs this field"), LegacyCursorScoreCodePrefixRule(prefix="REF"), LegacyCursorScoreVisibleGuardRule(limit=2.4), LegacyCursorScoreRequiredNameRule(message="legacy cursor score needs this field"), LegacyCursorScoreLabelLengthRule(max_length=64)],
    )


@dataclass
class LegacyCursorScoreView:
    """How screens and exports show a legacy cursor score."""

    code_text: str
    label: str
    contact_email_text: str
    name: str
    visible_text: str
    null_ratio: str
    owner_team_text: str
    row_count: str
    status_label: str


def to_legacy_cursor_score_view(item: LegacyCursorScore) -> LegacyCursorScoreView:
    return LegacyCursorScoreView(
        code_text=item.code,
        label=item.label,
        contact_email_text=item.contact_email,
        name=item.name,
        visible_text=f"{item.visible}",
        null_ratio=format(item.null_ratio, ".2f"),
        owner_team_text=item.owner_team,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cursor_score_views(items: list[LegacyCursorScore]) -> list[LegacyCursorScoreView]:
    views: list[LegacyCursorScoreView] = []
    for item in items:
        views.append(to_legacy_cursor_score_view(item))
    return views


def sum_legacy_cursor_score_view(view: LegacyCursorScoreView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_row_count = int(view.row_count)
    return parsed_null_ratio + float(parsed_row_count)


def classify_legacy_cursor_score(score: float) -> str:
    """Names the band a legacy cursor score score falls in."""
    if score < 23.0:
        return "critical"
    if score < 86.3:
        return "medium"
    return "elevated"


def legacy_cursor_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93023.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93023.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_cursor_score_code(code: str) -> str:
    """Puts a legacy cursor score code in its canonical LCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCS-"):
        return clean
    return f"LCS-{clean.replace(' ', '-')}"
