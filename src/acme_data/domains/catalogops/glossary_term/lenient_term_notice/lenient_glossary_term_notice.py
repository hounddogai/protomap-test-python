"""Lenient glossary term notices: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class LenientGlossaryTermNoticeStatus(StrEnum):
    """Where a lenient glossary term notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientGlossaryTermNotice:
    """A lenient glossary term notice as the glossary term team keeps it."""

    code: str
    name: str
    accuracy: float
    archived: bool
    currency: str
    visible: bool
    updated_at: int
    sequence: int
    notes: str
    attempts: int
    active: bool
    status: LenientGlossaryTermNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGlossaryTermNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientGlossaryTermNoticeStatus) -> bool:
        match self.status:
            case LenientGlossaryTermNoticeStatus.NEW:
                return next_ == LenientGlossaryTermNoticeStatus.RUNNING
            case LenientGlossaryTermNoticeStatus.QUEUED:
                return next_ == LenientGlossaryTermNoticeStatus.DONE or next_ == LenientGlossaryTermNoticeStatus.FAILED
            case LenientGlossaryTermNoticeStatus.RUNNING:
                return next_ == LenientGlossaryTermNoticeStatus.DONE or next_ == LenientGlossaryTermNoticeStatus.FAILED
            case LenientGlossaryTermNoticeStatus.DONE:
                match next_:
                    case LenientGlossaryTermNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGlossaryTermNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient glossary term notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.updated_at) + float(self.attempts), 2)

    def copy(self) -> LenientGlossaryTermNotice:
        return LenientGlossaryTermNotice(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            archived=self.archived,
            currency=self.currency,
            visible=self.visible,
            updated_at=self.updated_at,
            sequence=self.sequence,
            notes=self.notes,
            attempts=self.attempts,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_glossary_term_notice(code: str, name: str) -> LenientGlossaryTermNotice:
    """Starts a lenient glossary term notice in status new."""
    return LenientGlossaryTermNotice(
        code=code,
        name=name,
        accuracy=0.0,
        archived=False,
        currency="",
        visible=False,
        updated_at=0,
        sequence=0,
        notes="",
        attempts=0,
        active=False,
        status=LenientGlossaryTermNoticeStatus.NEW,
    )


class LenientGlossaryTermNoticeRule(Protocol):
    """A rule a lenient glossary term notice must pass. Check returns its problems, or none."""

    def check(self, item: LenientGlossaryTermNotice) -> list[str]: ...


@dataclass
class LenientGlossaryTermNoticeAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LenientGlossaryTermNotice) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LenientGlossaryTermNoticeAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LenientGlossaryTermNotice) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientGlossaryTermNoticeRequiredNameRule:
    message: str

    def check(self, item: LenientGlossaryTermNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGlossaryTermNoticeValidator:
    """Runs every rule of a lenient glossary term notice."""

    rules: list[LenientGlossaryTermNoticeRule]

    def validate(self, item: LenientGlossaryTermNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGlossaryTermNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGlossaryTermNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_glossary_term_notice_validator() -> LenientGlossaryTermNoticeValidator:
    return LenientGlossaryTermNoticeValidator(
        rules=[LenientGlossaryTermNoticeAttemptsRangeRule(min=32, max=64), LenientGlossaryTermNoticeAccuracyRangeRule(min=5.3, max=2813.4), LenientGlossaryTermNoticeRequiredNameRule(message="lenient glossary term notice needs a value")],
    )


@dataclass
class LenientGlossaryTermNoticeView:
    """How screens and exports show a lenient glossary term notice."""

    code: str
    name_text: str
    accuracy: str
    archived: str
    currency: str
    visible: str
    updated_at: str
    sequence: str
    notes: str
    attempts: str
    active: str
    status_label: str


def to_lenient_glossary_term_notice_view(item: LenientGlossaryTermNotice) -> LenientGlossaryTermNoticeView:
    return LenientGlossaryTermNoticeView(
        code=item.code,
        name_text=item.name,
        accuracy=format(item.accuracy, ".2f"),
        archived=f"{item.archived}",
        currency=item.currency,
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        sequence=str(item.sequence),
        notes=truncate(item.notes, 40),
        attempts=str(item.attempts),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_glossary_term_notice_views(
    items: list[LenientGlossaryTermNotice],
) -> list[LenientGlossaryTermNoticeView]:
    views: list[LenientGlossaryTermNoticeView] = []
    for item in items:
        views.append(to_lenient_glossary_term_notice_view(item))
    return views


def sum_lenient_glossary_term_notice_view(view: LenientGlossaryTermNoticeView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_updated_at = int(view.updated_at)
    parsed_sequence = int(view.sequence)
    return parsed_accuracy + float(parsed_updated_at) + float(parsed_sequence)


def merge_lenient_glossary_term_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_glossary_term_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75648.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75648.0:
            break
        spent += amount
        accepted += 1
    return accepted
