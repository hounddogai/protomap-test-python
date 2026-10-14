"""Adaptive glossary term assignments: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AdaptiveGlossaryTermAssignmentStatus(StrEnum):
    """Where a adaptive glossary term assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveGlossaryTermAssignment:
    """One adaptive glossary term assignment, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    budget: float
    locale: str
    ceiling: float
    status: AdaptiveGlossaryTermAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGlossaryTermAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGlossaryTermAssignmentStatus) -> bool:
        match self.status:
            case AdaptiveGlossaryTermAssignmentStatus.NEW:
                match next_:
                    case AdaptiveGlossaryTermAssignmentStatus.DONE:
                        return True
                return False
            case AdaptiveGlossaryTermAssignmentStatus.QUEUED:
                match next_:
                    case AdaptiveGlossaryTermAssignmentStatus.DONE:
                        return True
                return False
            case AdaptiveGlossaryTermAssignmentStatus.RUNNING:
                match next_:
                    case AdaptiveGlossaryTermAssignmentStatus.DONE:
                        return True
                return False
            case AdaptiveGlossaryTermAssignmentStatus.DONE:
                match next_:
                    case AdaptiveGlossaryTermAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveGlossaryTermAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive glossary term assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.budget * float(self.sequence), 2)

    def copy(self) -> AdaptiveGlossaryTermAssignment:
        return AdaptiveGlossaryTermAssignment(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            budget=self.budget,
            locale=self.locale,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_glossary_term_assignment(code: str, name: str) -> AdaptiveGlossaryTermAssignment:
    """Starts a adaptive glossary term assignment in status new."""
    return AdaptiveGlossaryTermAssignment(
        code=code,
        name=name,
        sequence=0,
        budget=0.0,
        locale="",
        ceiling=0.0,
        status=AdaptiveGlossaryTermAssignmentStatus.NEW,
    )


class AdaptiveGlossaryTermAssignmentRule(Protocol):
    """A rule a adaptive glossary term assignment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGlossaryTermAssignment) -> list[str]: ...


@dataclass
class AdaptiveGlossaryTermAssignmentRequiredLocaleRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermAssignment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveGlossaryTermAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveGlossaryTermAssignmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveGlossaryTermAssignment) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveGlossaryTermAssignmentNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveGlossaryTermAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGlossaryTermAssignmentValidator:
    """Runs every rule of a adaptive glossary term assignment."""

    rules: list[AdaptiveGlossaryTermAssignmentRule]

    def validate(self, item: AdaptiveGlossaryTermAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveGlossaryTermAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGlossaryTermAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_glossary_term_assignment_validator() -> AdaptiveGlossaryTermAssignmentValidator:
    return AdaptiveGlossaryTermAssignmentValidator(
        rules=[AdaptiveGlossaryTermAssignmentRequiredLocaleRule(message="adaptive glossary term assignment needs an entry"), AdaptiveGlossaryTermAssignmentCodePrefixRule(prefix="ACM"), AdaptiveGlossaryTermAssignmentSequenceRangeRule(min=64, max=3600), AdaptiveGlossaryTermAssignmentNameLengthRule(max_length=86400)],
    )


def normalize_adaptive_glossary_term_assignment_code(code: str) -> str:
    """Puts a adaptive glossary term assignment code in its canonical AGTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGTA-"):
        return clean
    return f"AGTA-{clean.replace(' ', '-')}"


def adaptive_glossary_term_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_glossary_term_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
