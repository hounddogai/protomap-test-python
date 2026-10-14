"""Tiered glossary term quotas: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredGlossaryTermQuotaStatus(StrEnum):
    """Where a tiered glossary term quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredGlossaryTermQuota:
    """One tiered glossary term quota, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    sequence: int
    revision: int
    accuracy: float
    owner_id: str
    margin: float
    checksum: str
    status: TieredGlossaryTermQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGlossaryTermQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredGlossaryTermQuotaStatus) -> bool:
        match self.status:
            case TieredGlossaryTermQuotaStatus.NEW:
                return next_ == TieredGlossaryTermQuotaStatus.RUNNING or next_ == TieredGlossaryTermQuotaStatus.DONE
            case TieredGlossaryTermQuotaStatus.QUEUED:
                return next_ == TieredGlossaryTermQuotaStatus.RUNNING or next_ == TieredGlossaryTermQuotaStatus.DONE
            case TieredGlossaryTermQuotaStatus.RUNNING:
                match next_:
                    case TieredGlossaryTermQuotaStatus.DONE | TieredGlossaryTermQuotaStatus.FAILED:
                        return True
                return False
            case TieredGlossaryTermQuotaStatus.DONE:
                return next_ == TieredGlossaryTermQuotaStatus.FAILED
        return False

    def move_to(self, next_: TieredGlossaryTermQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered glossary term quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.revision) - self.accuracy, 2)

    def copy(self) -> TieredGlossaryTermQuota:
        return TieredGlossaryTermQuota(
            code=self.code,
            label=self.label,
            segment=self.segment,
            sequence=self.sequence,
            revision=self.revision,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            margin=self.margin,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_glossary_term_quota(code: str, label: str) -> TieredGlossaryTermQuota:
    """Starts a tiered glossary term quota in status new."""
    return TieredGlossaryTermQuota(
        code=code,
        label=label,
        segment="",
        sequence=0,
        revision=0,
        accuracy=0.0,
        owner_id="",
        margin=0.0,
        checksum="",
        status=TieredGlossaryTermQuotaStatus.NEW,
    )


class TieredGlossaryTermQuotaRule(Protocol):
    """A rule a tiered glossary term quota must pass. Check returns its problems, or none."""

    def check(self, item: TieredGlossaryTermQuota) -> list[str]: ...


@dataclass
class TieredGlossaryTermQuotaSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TieredGlossaryTermQuota) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class TieredGlossaryTermQuotaRequiredLabelRule:
    message: str

    def check(self, item: TieredGlossaryTermQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGlossaryTermQuotaCodePrefixRule:
    prefix: str

    def check(self, item: TieredGlossaryTermQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredGlossaryTermQuotaValidator:
    """Runs every rule of a tiered glossary term quota."""

    rules: list[TieredGlossaryTermQuotaRule]

    def validate(self, item: TieredGlossaryTermQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredGlossaryTermQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGlossaryTermQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_glossary_term_quota_validator() -> TieredGlossaryTermQuotaValidator:
    return TieredGlossaryTermQuotaValidator(
        rules=[TieredGlossaryTermQuotaSequenceRangeRule(min=80, max=255), TieredGlossaryTermQuotaRequiredLabelRule(message="tiered glossary term quota needs this field"), TieredGlossaryTermQuotaCodePrefixRule(prefix="ACM")],
    )


@dataclass
class TieredGlossaryTermQuotaView:
    """How screens and exports show a tiered glossary term quota."""

    code: str
    label: str
    segment_text: str
    sequence: str
    revision: str
    accuracy: str
    owner_id: str
    margin: str
    checksum: str
    status_label: str


def to_tiered_glossary_term_quota_view(item: TieredGlossaryTermQuota) -> TieredGlossaryTermQuotaView:
    return TieredGlossaryTermQuotaView(
        code=item.code,
        label=item.label,
        segment_text=truncate(item.segment, 40),
        sequence=str(item.sequence),
        revision=str(item.revision),
        accuracy=format(item.accuracy, ".2f"),
        owner_id=item.owner_id,
        margin=format(item.margin, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_glossary_term_quota_views(items: list[TieredGlossaryTermQuota]) -> list[TieredGlossaryTermQuotaView]:
    views: list[TieredGlossaryTermQuotaView] = []
    for item in items:
        views.append(to_tiered_glossary_term_quota_view(item))
    return views


def sum_tiered_glossary_term_quota_view(view: TieredGlossaryTermQuotaView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_revision = int(view.revision)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_sequence) + float(parsed_revision) + parsed_accuracy


@dataclass
class TieredGlossaryTermQuotaReport:
    """Totals of tiered glossary term quotas by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_tiered_glossary_term_quota_report(
    title: str,
    items: list[TieredGlossaryTermQuota],
    clock: Clock,
) -> TieredGlossaryTermQuotaReport:
    groups: dict[str, list[TieredGlossaryTermQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredGlossaryTermQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return TieredGlossaryTermQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_glossary_term_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_glossary_term_quota_code(code: str) -> str:
    """Puts a tiered glossary term quota code in its canonical TGTQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGTQ-"):
        return clean
    return f"TGTQ-{clean.replace(' ', '-')}"


def tiered_glossary_term_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
