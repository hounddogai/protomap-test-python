"""Cursor drafts: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorDraftStatus(StrEnum):
    """Where a cursor draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorDraft:
    """The record of a cursor draft and its current status."""

    code: str
    label: str
    tags: list[str]
    attempts: int
    version: int
    column: str
    duration_minutes: int
    budget: float
    summary: str
    source: str
    status: CursorDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorDraftStatus) -> bool:
        match self.status:
            case CursorDraftStatus.CREATED:
                match next_:
                    case CursorDraftStatus.VALIDATED | CursorDraftStatus.RETIRED:
                        return True
                return False
            case CursorDraftStatus.VALIDATED:
                match next_:
                    case CursorDraftStatus.PUBLISHED:
                        return True
                return False
            case CursorDraftStatus.PUBLISHED:
                match next_:
                    case CursorDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'cursor draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.attempts) * float(self.version), 2)

    def copy(self) -> CursorDraft:
        return CursorDraft(
            code=self.code,
            label=self.label,
            tags=self.tags,
            attempts=self.attempts,
            version=self.version,
            column=self.column,
            duration_minutes=self.duration_minutes,
            budget=self.budget,
            summary=self.summary,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cursor_draft(code: str, label: str) -> CursorDraft:
    """Starts a cursor draft in status created."""
    return CursorDraft(
        code=code,
        label=label,
        tags=[],
        attempts=0,
        version=0,
        column="",
        duration_minutes=0,
        budget=0.0,
        summary="",
        source="",
        status=CursorDraftStatus.CREATED,
    )


class CursorDraftRule(Protocol):
    """A rule a cursor draft must pass. Check returns its problems, or none."""

    def check(self, item: CursorDraft) -> list[str]: ...


@dataclass
class CursorDraftLabelLengthRule:
    max_length: int

    def check(self, item: CursorDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorDraftCodeLengthRule:
    max_length: int

    def check(self, item: CursorDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorDraftRequiredLabelRule:
    message: str

    def check(self, item: CursorDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorDraftColumnLengthRule:
    max_length: int

    def check(self, item: CursorDraft) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorDraftCodePrefixRule:
    prefix: str

    def check(self, item: CursorDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorDraftValidator:
    """Runs every rule of a cursor draft."""

    rules: list[CursorDraftRule]

    def validate(self, item: CursorDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_draft_validator() -> CursorDraftValidator:
    return CursorDraftValidator(
        rules=[CursorDraftLabelLengthRule(max_length=64), CursorDraftCodeLengthRule(max_length=64), CursorDraftRequiredLabelRule(message="cursor draft needs this field"), CursorDraftColumnLengthRule(max_length=16), CursorDraftCodePrefixRule(prefix="Q")],
    )


@dataclass
class CursorDraftReport:
    """Totals of cursor drafts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_cursor_draft_report(title: str, items: list[CursorDraft], clock: Clock) -> CursorDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CursorDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_cursor_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cursor_draft(score: float) -> str:
    """Names the band a cursor draft score falls in."""
    if score < 45.2:
        return "high"
    if score < 47.7:
        return "elevated"
    if score < 47.8:
        return "ok"
    if score < 92.6:
        return "minimal"
    return "low"


def cursor_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
