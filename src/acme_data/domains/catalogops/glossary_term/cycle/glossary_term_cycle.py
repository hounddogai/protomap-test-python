"""Glossary term cycles: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.score.glossary_term_budget import classify_glossary_term_budget
from acme_data.domains.catalogops.glossary_term.score.glossary_term_target import GlossaryTermTarget
from acme_data.kit.text import normalize


class GlossaryTermCycleStatus(StrEnum):
    """Where a glossary term cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlossaryTermCycle:
    """One glossary term cycle, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    null_ratio: float
    retries: int
    approved: bool
    created_at: int
    maximum: float
    status: GlossaryTermCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermCycleStatus) -> bool:
        match self.status:
            case GlossaryTermCycleStatus.PROPOSED:
                return next_ == GlossaryTermCycleStatus.APPROVED or next_ == GlossaryTermCycleStatus.WITHDRAWN
            case GlossaryTermCycleStatus.APPROVED:
                match next_:
                    case GlossaryTermCycleStatus.WITHDRAWN:
                        return True
                return False
            case GlossaryTermCycleStatus.REJECTED:
                match next_:
                    case GlossaryTermCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.sequence) - float(self.created_at), 2)

    def copy(self) -> GlossaryTermCycle:
        return GlossaryTermCycle(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            null_ratio=self.null_ratio,
            retries=self.retries,
            approved=self.approved,
            created_at=self.created_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_cycle(code: str, name: str) -> GlossaryTermCycle:
    """Starts a glossary term cycle in status proposed."""
    return GlossaryTermCycle(
        code=code,
        name=name,
        sequence=0,
        null_ratio=0.0,
        retries=0,
        approved=False,
        created_at=0,
        maximum=0.0,
        status=GlossaryTermCycleStatus.PROPOSED,
    )


class GlossaryTermCycleRule(Protocol):
    """A rule a glossary term cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermCycle) -> list[str]: ...


@dataclass
class GlossaryTermCycleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermCycle) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermCycleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermCycle) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermCycleApprovedGuardRule:
    limit: int

    def check(self, item: GlossaryTermCycle) -> list[str]:
        if item.approved and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while approved"]
        return []


@dataclass
class GlossaryTermCycleValidator:
    """Runs every rule of a glossary term cycle."""

    rules: list[GlossaryTermCycleRule]

    def validate(self, item: GlossaryTermCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_cycle_validator() -> GlossaryTermCycleValidator:
    return GlossaryTermCycleValidator(
        rules=[GlossaryTermCycleNullRatioRangeRule(min=7.9, max=2266.6), GlossaryTermCycleCreatedAtRangeRule(min=1000, max=86400), GlossaryTermCycleApprovedGuardRule(limit=64)],
    )


@dataclass
class GlossaryTermCycleView:
    """How screens and exports show a glossary term cycle."""

    code_text: str
    name: str
    sequence: str
    null_ratio: str
    retries: str
    approved_text: str
    created_at: str
    maximum: str
    status_label: str


def to_glossary_term_cycle_view(item: GlossaryTermCycle) -> GlossaryTermCycleView:
    return GlossaryTermCycleView(
        code_text=item.code,
        name=item.name,
        sequence=str(item.sequence),
        null_ratio=format(item.null_ratio, ".2f"),
        retries=str(item.retries),
        approved_text=f"{item.approved}",
        created_at=str(item.created_at),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_cycle_views(items: list[GlossaryTermCycle]) -> list[GlossaryTermCycleView]:
    views: list[GlossaryTermCycleView] = []
    for item in items:
        views.append(to_glossary_term_cycle_view(item))
    return views


def sum_glossary_term_cycle_view(view: GlossaryTermCycleView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_null_ratio = float(view.null_ratio)
    parsed_retries = int(view.retries)
    return float(parsed_sequence) + parsed_null_ratio + float(parsed_retries)


def glossary_term_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85575.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85575.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_glossary_term_cycle_code(code: str) -> str:
    """Puts a glossary term cycle code in its canonical GTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTC-"):
        return clean
    return f"GTC-{clean.replace(' ', '-')}"


def summarize_glossary_term_targets_for_cycle(items: list[GlossaryTermTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_glossary_term_cycles_from_target(items: list[GlossaryTermTarget]) -> list[GlossaryTermCycle]:
    out: list[GlossaryTermCycle] = []
    for item in items:
        derived = new_glossary_term_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_glossary_term_cycle(item: GlossaryTermCycle) -> str:
    return classify_glossary_term_budget(item.adjusted_load())
