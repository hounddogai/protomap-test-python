"""Legacy classification windows: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.score.glossary_term_budget import classify_glossary_term_budget
from acme_data.domains.catalogops.glossary_term.score.glossary_term_score import GlossaryTermScore
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyClassificationWindowStatus(StrEnum):
    """Where a legacy classification window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyClassificationWindow:
    """The record of a legacy classification window and its current status."""

    code: str
    name: str
    weight: float
    minimum: float
    tags: list[str]
    watermark: int
    created_at: int
    owner_team: str
    attempts: int
    status: LegacyClassificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyClassificationWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyClassificationWindowStatus) -> bool:
        match self.status:
            case LegacyClassificationWindowStatus.REQUESTED:
                return next_ == LegacyClassificationWindowStatus.REVOKED
            case LegacyClassificationWindowStatus.GRANTED:
                return next_ == LegacyClassificationWindowStatus.REVOKED
            case LegacyClassificationWindowStatus.REVOKED:
                match next_:
                    case LegacyClassificationWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyClassificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy classification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.weight - float(self.watermark), 2)

    def copy(self) -> LegacyClassificationWindow:
        return LegacyClassificationWindow(
            code=self.code,
            name=self.name,
            weight=self.weight,
            minimum=self.minimum,
            tags=self.tags,
            watermark=self.watermark,
            created_at=self.created_at,
            owner_team=self.owner_team,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_classification_window(code: str, name: str) -> LegacyClassificationWindow:
    """Starts a legacy classification window in status requested."""
    return LegacyClassificationWindow(
        code=code,
        name=name,
        weight=0.0,
        minimum=0.0,
        tags=[],
        watermark=0,
        created_at=0,
        owner_team="",
        attempts=0,
        status=LegacyClassificationWindowStatus.REQUESTED,
    )


class LegacyClassificationWindowRule(Protocol):
    """A rule a legacy classification window must pass. Check returns its problems, or none."""

    def check(self, item: LegacyClassificationWindow) -> list[str]: ...


@dataclass
class LegacyClassificationWindowNameLengthRule:
    max_length: int

    def check(self, item: LegacyClassificationWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyClassificationWindowOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LegacyClassificationWindow) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyClassificationWindowCodePrefixRule:
    prefix: str

    def check(self, item: LegacyClassificationWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyClassificationWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LegacyClassificationWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LegacyClassificationWindowValidator:
    """Runs every rule of a legacy classification window."""

    rules: list[LegacyClassificationWindowRule]

    def validate(self, item: LegacyClassificationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyClassificationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyClassificationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_classification_window_validator() -> LegacyClassificationWindowValidator:
    return LegacyClassificationWindowValidator(
        rules=[LegacyClassificationWindowNameLengthRule(max_length=120), LegacyClassificationWindowOwnerTeamLengthRule(max_length=16), LegacyClassificationWindowCodePrefixRule(prefix="OPS"), LegacyClassificationWindowTagsLimitRule(max_count=1000, banned=["regional"])],
    )


def legacy_classification_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_classification_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-classification-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_classification_window(score: float) -> str:
    """Names the band a legacy classification window score falls in."""
    if score < 5.2:
        return "minimal"
    if score < 10.5:
        return "low"
    if score < 76.7:
        return "watch"
    if score < 91.7:
        return "elevated"
    return "medium"


def summarize_glossary_term_scores_for_window(items: list[GlossaryTermScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_classification_windows_from_score(
    items: list[GlossaryTermScore],
) -> list[LegacyClassificationWindow]:
    out: list[LegacyClassificationWindow] = []
    for item in items:
        derived = new_legacy_classification_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_legacy_classification_window(item: LegacyClassificationWindow) -> str:
    return classify_glossary_term_budget(item.projected_volume())
