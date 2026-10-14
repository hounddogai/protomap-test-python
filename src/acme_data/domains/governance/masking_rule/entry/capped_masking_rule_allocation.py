"""Capped masking rule allocations: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedMaskingRuleAllocationStatus(StrEnum):
    """Where a capped masking rule allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedMaskingRuleAllocation:
    """A capped masking rule allocation. Its code is unique within a tenant."""

    code: str
    label: str
    unit: str
    channel: str
    timezone: str
    freshness_hours: int
    retries: int
    duration_minutes: int
    sample_rate: float
    batch_size: int
    owner_id: str
    status: CappedMaskingRuleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMaskingRuleAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedMaskingRuleAllocationStatus) -> bool:
        match self.status:
            case CappedMaskingRuleAllocationStatus.CREATED:
                return next_ == CappedMaskingRuleAllocationStatus.PUBLISHED or next_ == CappedMaskingRuleAllocationStatus.RETIRED
            case CappedMaskingRuleAllocationStatus.VALIDATED:
                return next_ == CappedMaskingRuleAllocationStatus.PUBLISHED
            case CappedMaskingRuleAllocationStatus.PUBLISHED:
                return next_ == CappedMaskingRuleAllocationStatus.RETIRED
        return False

    def move_to(self, next_: CappedMaskingRuleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped masking rule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped masking rule allocation'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.batch_size), 2)

    def copy(self) -> CappedMaskingRuleAllocation:
        return CappedMaskingRuleAllocation(
            code=self.code,
            label=self.label,
            unit=self.unit,
            channel=self.channel,
            timezone=self.timezone,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_masking_rule_allocation(code: str, label: str) -> CappedMaskingRuleAllocation:
    """Starts a capped masking rule allocation in status created."""
    return CappedMaskingRuleAllocation(
        code=code,
        label=label,
        unit="",
        channel="",
        timezone="",
        freshness_hours=0,
        retries=0,
        duration_minutes=0,
        sample_rate=0.0,
        batch_size=0,
        owner_id="",
        status=CappedMaskingRuleAllocationStatus.CREATED,
    )


class CappedMaskingRuleAllocationRule(Protocol):
    """A rule a capped masking rule allocation must pass. Check returns its problems, or none."""

    def check(self, item: CappedMaskingRuleAllocation) -> list[str]: ...


@dataclass
class CappedMaskingRuleAllocationCodePrefixRule:
    prefix: str

    def check(self, item: CappedMaskingRuleAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedMaskingRuleAllocationRequiredLabelRule:
    message: str

    def check(self, item: CappedMaskingRuleAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMaskingRuleAllocationRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CappedMaskingRuleAllocation) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class CappedMaskingRuleAllocationChannelLengthRule:
    max_length: int

    def check(self, item: CappedMaskingRuleAllocation) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMaskingRuleAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedMaskingRuleAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class CappedMaskingRuleAllocationValidator:
    """Runs every rule of a capped masking rule allocation."""

    rules: list[CappedMaskingRuleAllocationRule]

    def validate(self, item: CappedMaskingRuleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMaskingRuleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMaskingRuleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_masking_rule_allocation_validator() -> CappedMaskingRuleAllocationValidator:
    return CappedMaskingRuleAllocationValidator(
        rules=[CappedMaskingRuleAllocationCodePrefixRule(prefix="Q"), CappedMaskingRuleAllocationRequiredLabelRule(message="capped masking rule allocation needs this field"), CappedMaskingRuleAllocationRetriesRangeRule(min=32, max=1000), CappedMaskingRuleAllocationChannelLengthRule(max_length=3600), CappedMaskingRuleAllocationAllowedCodeRule(allowed=["primary", "seasonal", "lenient"])],
    )


@dataclass
class CappedMaskingRuleAllocationView:
    """How screens and exports show a capped masking rule allocation."""

    code_text: str
    label_text: str
    unit: str
    channel: str
    timezone: str
    freshness_hours: str
    retries_text: str
    duration_minutes: str
    sample_rate_text: str
    batch_size: str
    owner_id_text: str
    status_label: str


def to_capped_masking_rule_allocation_view(item: CappedMaskingRuleAllocation) -> CappedMaskingRuleAllocationView:
    return CappedMaskingRuleAllocationView(
        code_text=item.code,
        label_text=truncate(item.label, 80),
        unit=item.unit,
        channel=item.channel,
        timezone=item.timezone,
        freshness_hours=str(item.freshness_hours),
        retries_text=str(item.retries),
        duration_minutes=str(item.duration_minutes),
        sample_rate_text=format(item.sample_rate, ".2f"),
        batch_size=str(item.batch_size),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_capped_masking_rule_allocation_views(
    items: list[CappedMaskingRuleAllocation],
) -> list[CappedMaskingRuleAllocationView]:
    views: list[CappedMaskingRuleAllocationView] = []
    for item in items:
        views.append(to_capped_masking_rule_allocation_view(item))
    return views


def sum_capped_masking_rule_allocation_view(view: CappedMaskingRuleAllocationView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_retries = int(view.retries_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_freshness_hours) + float(parsed_retries) + float(parsed_duration_minutes)


@dataclass
class CappedMaskingRuleAllocationReport:
    """Totals of capped masking rule allocations by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_capped_masking_rule_allocation_report(
    title: str,
    items: list[CappedMaskingRuleAllocation],
    clock: Clock,
) -> CappedMaskingRuleAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedMaskingRuleAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_masking_rule_allocation_code(code: str) -> str:
    """Puts a capped masking rule allocation code in its canonical CMRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CMRA-"):
        return clean
    return f"CMRA-{clean.replace(' ', '-')}"


def capped_masking_rule_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
