"""Lenient consent rollups: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LenientConsentRollupStatus(StrEnum):
    """Where a lenient consent rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientConsentRollup:
    """One lenient consent rollup, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    limit: int
    label: str
    owner_team: str
    ceiling: float
    tags: list[str]
    rate: float
    status: LenientConsentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConsentRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientConsentRollupStatus) -> bool:
        match self.status:
            case LenientConsentRollupStatus.DRAFT:
                return next_ == LenientConsentRollupStatus.ACTIVE or next_ == LenientConsentRollupStatus.CLOSED
            case LenientConsentRollupStatus.PENDING:
                return next_ == LenientConsentRollupStatus.SUSPENDED
            case LenientConsentRollupStatus.ACTIVE:
                match next_:
                    case LenientConsentRollupStatus.SUSPENDED | LenientConsentRollupStatus.CLOSED:
                        return True
                return False
            case LenientConsentRollupStatus.SUSPENDED:
                match next_:
                    case LenientConsentRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientConsentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient consent rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient consent rollup'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.limit) - self.ceiling, 2)

    def copy(self) -> LenientConsentRollup:
        return LenientConsentRollup(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            limit=self.limit,
            label=self.label,
            owner_team=self.owner_team,
            ceiling=self.ceiling,
            tags=self.tags,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_consent_rollup(code: str, title: str) -> LenientConsentRollup:
    """Starts a lenient consent rollup in status draft."""
    return LenientConsentRollup(
        code=code,
        title=title,
        attributes={},
        limit=0,
        label="",
        owner_team="",
        ceiling=0.0,
        tags=[],
        rate=0.0,
        status=LenientConsentRollupStatus.DRAFT,
    )


class LenientConsentRollupRule(Protocol):
    """A rule a lenient consent rollup must pass. Check returns its problems, or none."""

    def check(self, item: LenientConsentRollup) -> list[str]: ...


@dataclass
class LenientConsentRollupRequiredLabelRule:
    message: str

    def check(self, item: LenientConsentRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentRollupCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LenientConsentRollup) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientConsentRollupRequiredTitleRule:
    message: str

    def check(self, item: LenientConsentRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentRollupRequiredOwnerTeamRule:
    message: str

    def check(self, item: LenientConsentRollup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentRollupValidator:
    """Runs every rule of a lenient consent rollup."""

    rules: list[LenientConsentRollupRule]

    def validate(self, item: LenientConsentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientConsentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConsentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_consent_rollup_validator() -> LenientConsentRollupValidator:
    return LenientConsentRollupValidator(
        rules=[LenientConsentRollupRequiredLabelRule(message="lenient consent rollup needs a value"), LenientConsentRollupCeilingRangeRule(min=6.4, max=2294.5), LenientConsentRollupRequiredTitleRule(message="lenient consent rollup needs an entry"), LenientConsentRollupRequiredOwnerTeamRule(message="lenient consent rollup needs this field")],
    )


@dataclass
class LenientConsentRollupView:
    """How screens and exports show a lenient consent rollup."""

    code: str
    title_text: str
    limit: str
    label: str
    owner_team_text: str
    ceiling_text: str
    rate: str
    status_label: str


def to_lenient_consent_rollup_view(item: LenientConsentRollup) -> LenientConsentRollupView:
    return LenientConsentRollupView(
        code=item.code,
        title_text=item.title,
        limit=str(item.limit),
        label=truncate(item.label, 40),
        owner_team_text=truncate(item.owner_team, 64),
        ceiling_text=format(item.ceiling, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_consent_rollup_views(items: list[LenientConsentRollup]) -> list[LenientConsentRollupView]:
    views: list[LenientConsentRollupView] = []
    for item in items:
        views.append(to_lenient_consent_rollup_view(item))
    return views


def sum_lenient_consent_rollup_view(view: LenientConsentRollupView) -> float:
    parsed_limit = int(view.limit)
    parsed_ceiling = float(view.ceiling_text)
    parsed_rate = float(view.rate)
    return float(parsed_limit) + parsed_ceiling + parsed_rate


def classify_lenient_consent_rollup(score: float) -> str:
    """Names the band a lenient consent rollup score falls in."""
    if score < 3.9:
        return "elevated"
    if score < 17.7:
        return "watch"
    if score < 55.5:
        return "high"
    if score < 74.3:
        return "medium"
    return "low"


def merge_lenient_consent_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_consent_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_lenient_consent_rollup_code(code: str) -> str:
    """Puts a lenient consent rollup code in its canonical LCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCR-"):
        return clean
    return f"LCR-{clean.replace(' ', '-')}"
