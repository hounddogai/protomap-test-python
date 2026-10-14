"""Legacy cache entry preferences: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyCacheEntryPreferenceStatus(StrEnum):
    """Where a legacy cache entry preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyCacheEntryPreference:
    """One legacy cache entry preference, with what the planners need to act on it."""

    code: str
    label: str
    accuracy: float
    created_at: int
    expires_at: int
    schema_version: int
    score: float
    status: LegacyCacheEntryPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCacheEntryPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyCacheEntryPreferenceStatus) -> bool:
        match self.status:
            case LegacyCacheEntryPreferenceStatus.IDLE:
                return next_ == LegacyCacheEntryPreferenceStatus.READY or next_ == LegacyCacheEntryPreferenceStatus.STOPPED
            case LegacyCacheEntryPreferenceStatus.WARMING:
                return next_ == LegacyCacheEntryPreferenceStatus.READY
            case LegacyCacheEntryPreferenceStatus.READY:
                match next_:
                    case LegacyCacheEntryPreferenceStatus.DRAINING | LegacyCacheEntryPreferenceStatus.STOPPED:
                        return True
                return False
            case LegacyCacheEntryPreferenceStatus.DRAINING:
                return next_ == LegacyCacheEntryPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: LegacyCacheEntryPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cache entry preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.score - float(self.created_at), 2)

    def copy(self) -> LegacyCacheEntryPreference:
        return LegacyCacheEntryPreference(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            created_at=self.created_at,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_cache_entry_preference(code: str, label: str) -> LegacyCacheEntryPreference:
    """Starts a legacy cache entry preference in status idle."""
    return LegacyCacheEntryPreference(
        code=code,
        label=label,
        accuracy=0.0,
        created_at=0,
        expires_at=0,
        schema_version=0,
        score=0.0,
        status=LegacyCacheEntryPreferenceStatus.IDLE,
    )


class LegacyCacheEntryPreferenceRule(Protocol):
    """A rule a legacy cache entry preference must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCacheEntryPreference) -> list[str]: ...


@dataclass
class LegacyCacheEntryPreferenceAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCacheEntryPreference) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCacheEntryPreferenceRequiredLabelRule:
    message: str

    def check(self, item: LegacyCacheEntryPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCacheEntryPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: LegacyCacheEntryPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCacheEntryPreferenceValidator:
    """Runs every rule of a legacy cache entry preference."""

    rules: list[LegacyCacheEntryPreferenceRule]

    def validate(self, item: LegacyCacheEntryPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCacheEntryPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCacheEntryPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cache_entry_preference_validator() -> LegacyCacheEntryPreferenceValidator:
    return LegacyCacheEntryPreferenceValidator(
        rules=[LegacyCacheEntryPreferenceAccuracyRangeRule(min=6.0, max=4715.1), LegacyCacheEntryPreferenceRequiredLabelRule(message="legacy cache entry preference needs a value"), LegacyCacheEntryPreferenceLabelLengthRule(max_length=80)],
    )


@dataclass
class LegacyCacheEntryPreferenceView:
    """How screens and exports show a legacy cache entry preference."""

    code: str
    label: str
    accuracy: str
    created_at_text: str
    expires_at: str
    schema_version_text: str
    score: str
    status_label: str


def to_legacy_cache_entry_preference_view(item: LegacyCacheEntryPreference) -> LegacyCacheEntryPreferenceView:
    return LegacyCacheEntryPreferenceView(
        code=truncate(item.code, 80),
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        created_at_text=str(item.created_at),
        expires_at=str(item.expires_at),
        schema_version_text=str(item.schema_version),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cache_entry_preference_views(
    items: list[LegacyCacheEntryPreference],
) -> list[LegacyCacheEntryPreferenceView]:
    views: list[LegacyCacheEntryPreferenceView] = []
    for item in items:
        views.append(to_legacy_cache_entry_preference_view(item))
    return views


def sum_legacy_cache_entry_preference_view(view: LegacyCacheEntryPreferenceView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_created_at = int(view.created_at_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_accuracy + float(parsed_created_at) + float(parsed_expires_at)


def legacy_cache_entry_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_legacy_cache_entry_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
