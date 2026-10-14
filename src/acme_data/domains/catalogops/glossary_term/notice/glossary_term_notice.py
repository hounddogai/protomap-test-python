"""Glossary term notices: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermNoticeStatus(StrEnum):
    """Where a glossary term notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermNotice:
    """The record of a glossary term notice and its current status."""

    code: str
    name: str
    category: str
    sequence: int
    revision: int
    duration_minutes: int
    job_id: str
    sample_rate: float
    floor_value: float
    visible: bool
    threshold: float
    status: GlossaryTermNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermNoticeStatus) -> bool:
        match self.status:
            case GlossaryTermNoticeStatus.REQUESTED:
                match next_:
                    case GlossaryTermNoticeStatus.GRANTED:
                        return True
                return False
            case GlossaryTermNoticeStatus.GRANTED:
                match next_:
                    case GlossaryTermNoticeStatus.EXPIRED:
                        return True
                return False
            case GlossaryTermNoticeStatus.REVOKED:
                return next_ == GlossaryTermNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: GlossaryTermNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'glossary term notice'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.sample_rate - float(self.sequence), 2)

    def copy(self) -> GlossaryTermNotice:
        return GlossaryTermNotice(
            code=self.code,
            name=self.name,
            category=self.category,
            sequence=self.sequence,
            revision=self.revision,
            duration_minutes=self.duration_minutes,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            floor_value=self.floor_value,
            visible=self.visible,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_glossary_term_notice(code: str, name: str) -> GlossaryTermNotice:
    """Starts a glossary term notice in status requested."""
    return GlossaryTermNotice(
        code=code,
        name=name,
        category="",
        sequence=0,
        revision=0,
        duration_minutes=0,
        job_id="",
        sample_rate=0.0,
        floor_value=0.0,
        visible=False,
        threshold=0.0,
        status=GlossaryTermNoticeStatus.REQUESTED,
    )


class GlossaryTermNoticeRule(Protocol):
    """A rule a glossary term notice must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermNotice) -> list[str]: ...


@dataclass
class GlossaryTermNoticeCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermNoticeNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermNoticeCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermNoticeVisibleGuardRule:
    limit: int

    def check(self, item: GlossaryTermNotice) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class GlossaryTermNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlossaryTermNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class GlossaryTermNoticeValidator:
    """Runs every rule of a glossary term notice."""

    rules: list[GlossaryTermNoticeRule]

    def validate(self, item: GlossaryTermNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_notice_validator() -> GlossaryTermNoticeValidator:
    return GlossaryTermNoticeValidator(
        rules=[GlossaryTermNoticeCodeLengthRule(max_length=86400), GlossaryTermNoticeNameLengthRule(max_length=120), GlossaryTermNoticeCodePrefixRule(prefix="REF"), GlossaryTermNoticeVisibleGuardRule(limit=16), GlossaryTermNoticeAllowedCodeRule(allowed=["scheduled"])],
    )


@dataclass
class GlossaryTermNoticeView:
    """How screens and exports show a glossary term notice."""

    code_text: str
    name: str
    category: str
    sequence: str
    revision: str
    duration_minutes: str
    job_id: str
    sample_rate: str
    floor_value: str
    visible: str
    threshold: str
    status_label: str


def to_glossary_term_notice_view(item: GlossaryTermNotice) -> GlossaryTermNoticeView:
    return GlossaryTermNoticeView(
        code_text=truncate(item.code, 40),
        name=item.name,
        category=item.category,
        sequence=str(item.sequence),
        revision=str(item.revision),
        duration_minutes=str(item.duration_minutes),
        job_id=item.job_id,
        sample_rate=format(item.sample_rate, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        visible=f"{item.visible}",
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_notice_views(items: list[GlossaryTermNotice]) -> list[GlossaryTermNoticeView]:
    views: list[GlossaryTermNoticeView] = []
    for item in items:
        views.append(to_glossary_term_notice_view(item))
    return views


def sum_glossary_term_notice_view(view: GlossaryTermNoticeView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_revision = int(view.revision)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_sequence) + float(parsed_revision) + float(parsed_duration_minutes)


@dataclass
class GlossaryTermNoticeReport:
    """Totals of glossary term notices by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_glossary_term_notice_report(
    title: str,
    items: list[GlossaryTermNotice],
    clock: Clock,
) -> GlossaryTermNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def glossary_term_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_glossary_term_notice_code(code: str) -> str:
    """Puts a glossary term notice code in its canonical GTN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTN-"):
        return clean
    return f"GTN-{clean.replace(' ', '-')}"
