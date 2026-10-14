"""Schema windows: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class SchemaWindowStatus(StrEnum):
    """Where a schema window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SchemaWindow:
    """One schema window, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    limit: int
    freshness_hours: int
    checksum: str
    reviewer: str
    null_ratio: float
    locale: str
    active: bool
    status: SchemaWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SchemaWindowStatus) -> bool:
        match self.status:
            case SchemaWindowStatus.PROPOSED:
                match next_:
                    case SchemaWindowStatus.APPROVED | SchemaWindowStatus.WITHDRAWN:
                        return True
                return False
            case SchemaWindowStatus.APPROVED:
                return next_ == SchemaWindowStatus.WITHDRAWN
            case SchemaWindowStatus.REJECTED:
                match next_:
                    case SchemaWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schema window'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.limit) + float(self.freshness_hours), 2)

    def copy(self) -> SchemaWindow:
        return SchemaWindow(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            locale=self.locale,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_schema_window(code: str, label: str) -> SchemaWindow:
    """Starts a schema window in status proposed."""
    return SchemaWindow(
        code=code,
        label=label,
        owner_team="",
        limit=0,
        freshness_hours=0,
        checksum="",
        reviewer="",
        null_ratio=0.0,
        locale="",
        active=False,
        status=SchemaWindowStatus.PROPOSED,
    )


class SchemaWindowRule(Protocol):
    """A rule a schema window must pass. Check returns its problems, or none."""

    def check(self, item: SchemaWindow) -> list[str]: ...


@dataclass
class SchemaWindowRequiredOwnerTeamRule:
    message: str

    def check(self, item: SchemaWindow) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaWindowLimitRangeRule:
    min: int
    max: int

    def check(self, item: SchemaWindow) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class SchemaWindowRequiredLabelRule:
    message: str

    def check(self, item: SchemaWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaWindowCodeLengthRule:
    max_length: int

    def check(self, item: SchemaWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaWindowAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: SchemaWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is duplicated"]
        return []


@dataclass
class SchemaWindowCodePrefixRule:
    prefix: str

    def check(self, item: SchemaWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaWindowValidator:
    """Runs every rule of a schema window."""

    rules: list[SchemaWindowRule]

    def validate(self, item: SchemaWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_window_validator() -> SchemaWindowValidator:
    return SchemaWindowValidator(
        rules=[SchemaWindowRequiredOwnerTeamRule(message="schema window needs a value"), SchemaWindowLimitRangeRule(min=16, max=3600), SchemaWindowRequiredLabelRule(message="schema window needs an entry"), SchemaWindowCodeLengthRule(max_length=3600), SchemaWindowAllowedChecksumRule(allowed=["manual"]), SchemaWindowCodePrefixRule(prefix="ACM")],
    )


@dataclass
class SchemaWindowView:
    """How screens and exports show a schema window."""

    code: str
    label: str
    owner_team_text: str
    limit_text: str
    freshness_hours: str
    checksum: str
    reviewer_text: str
    null_ratio_text: str
    locale_text: str
    active: str
    status_label: str


def to_schema_window_view(item: SchemaWindow) -> SchemaWindowView:
    return SchemaWindowView(
        code=item.code,
        label=item.label,
        owner_team_text=truncate(item.owner_team, 120),
        limit_text=str(item.limit),
        freshness_hours=str(item.freshness_hours),
        checksum=item.checksum,
        reviewer_text=item.reviewer,
        null_ratio_text=format(item.null_ratio, ".2f"),
        locale_text=item.locale,
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_schema_window_views(items: list[SchemaWindow]) -> list[SchemaWindowView]:
    views: list[SchemaWindowView] = []
    for item in items:
        views.append(to_schema_window_view(item))
    return views


def sum_schema_window_view(view: SchemaWindowView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_limit) + float(parsed_freshness_hours) + parsed_null_ratio


def schema_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schema_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def schema_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
