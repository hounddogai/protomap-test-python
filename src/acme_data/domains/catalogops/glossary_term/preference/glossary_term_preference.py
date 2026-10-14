"""Glossary term preferences: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlossaryTermPreferenceStatus(StrEnum):
    """Where a glossary term preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermPreference:
    """One glossary term preference, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    archived: bool
    expires_at: int
    phone: str
    discount: float
    batch_size: int
    sample_rate: float
    active: bool
    ends_at: int
    status: GlossaryTermPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermPreferenceStatus) -> bool:
        match self.status:
            case GlossaryTermPreferenceStatus.REQUESTED:
                return next_ == GlossaryTermPreferenceStatus.GRANTED
            case GlossaryTermPreferenceStatus.GRANTED:
                match next_:
                    case GlossaryTermPreferenceStatus.REVOKED | GlossaryTermPreferenceStatus.EXPIRED:
                        return True
                return False
            case GlossaryTermPreferenceStatus.REVOKED:
                return next_ == GlossaryTermPreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: GlossaryTermPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'glossary term preference'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.discount * float(self.expires_at), 2)

    def copy(self) -> GlossaryTermPreference:
        return GlossaryTermPreference(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            archived=self.archived,
            expires_at=self.expires_at,
            phone=self.phone,
            discount=self.discount,
            batch_size=self.batch_size,
            sample_rate=self.sample_rate,
            active=self.active,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_glossary_term_preference(code: str, title: str) -> GlossaryTermPreference:
    """Starts a glossary term preference in status requested."""
    return GlossaryTermPreference(
        code=code,
        title=title,
        floor_value=0.0,
        archived=False,
        expires_at=0,
        phone="",
        discount=0.0,
        batch_size=0,
        sample_rate=0.0,
        active=False,
        ends_at=0,
        status=GlossaryTermPreferenceStatus.REQUESTED,
    )


class GlossaryTermPreferenceRule(Protocol):
    """A rule a glossary term preference must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermPreference) -> list[str]: ...


@dataclass
class GlossaryTermPreferenceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermPreference) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermPreferenceRequiredPhoneRule:
    message: str

    def check(self, item: GlossaryTermPreference) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermPreferenceArchivedGuardRule:
    limit: float

    def check(self, item: GlossaryTermPreference) -> list[str]:
        if item.archived and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlossaryTermPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermPreferenceValidator:
    """Runs every rule of a glossary term preference."""

    rules: list[GlossaryTermPreferenceRule]

    def validate(self, item: GlossaryTermPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_preference_validator() -> GlossaryTermPreferenceValidator:
    return GlossaryTermPreferenceValidator(
        rules=[GlossaryTermPreferenceFloorValueRangeRule(min=9.6, max=3881.3), GlossaryTermPreferenceRequiredPhoneRule(message="glossary term preference needs a value"), GlossaryTermPreferenceArchivedGuardRule(limit=6.5), GlossaryTermPreferenceCodePrefixRule(prefix="Q")],
    )


@dataclass
class GlossaryTermPreferenceView:
    """How screens and exports show a glossary term preference."""

    code: str
    title: str
    floor_value_text: str
    archived: str
    expires_at_text: str
    phone: str
    discount_text: str
    batch_size_text: str
    sample_rate: str
    active: str
    ends_at_text: str
    status_label: str


def to_glossary_term_preference_view(item: GlossaryTermPreference) -> GlossaryTermPreferenceView:
    return GlossaryTermPreferenceView(
        code=item.code,
        title=truncate(item.title, 64),
        floor_value_text=format(item.floor_value, ".2f"),
        archived=f"{item.archived}",
        expires_at_text=str(item.expires_at),
        phone=item.phone,
        discount_text=format(item.discount, ".2f"),
        batch_size_text=str(item.batch_size),
        sample_rate=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_preference_views(items: list[GlossaryTermPreference]) -> list[GlossaryTermPreferenceView]:
    views: list[GlossaryTermPreferenceView] = []
    for item in items:
        views.append(to_glossary_term_preference_view(item))
    return views


def sum_glossary_term_preference_view(view: GlossaryTermPreferenceView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_expires_at = int(view.expires_at_text)
    parsed_discount = float(view.discount_text)
    return parsed_floor_value + float(parsed_expires_at) + parsed_discount


def glossary_term_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_glossary_term_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
