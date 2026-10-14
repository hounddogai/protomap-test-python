"""Masking rule entries: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.group.adaptive_consent_group import AdaptiveConsentGroup
from acme_data.domains.governance.consent.group.rolling_consent_claim import rolling_consent_claim_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRuleEntryStatus(StrEnum):
    """Where a masking rule entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MaskingRuleEntry:
    """The record of a masking rule entry and its current status."""

    code: str
    label: str
    tags: list[str]
    summary: str
    dataset_id: str
    source: str
    grace_days: int
    column: str
    phone: str
    capacity: int
    status: MaskingRuleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleEntryStatus) -> bool:
        match self.status:
            case MaskingRuleEntryStatus.PROPOSED:
                match next_:
                    case MaskingRuleEntryStatus.APPROVED | MaskingRuleEntryStatus.REJECTED:
                        return True
                return False
            case MaskingRuleEntryStatus.APPROVED:
                return next_ == MaskingRuleEntryStatus.REJECTED or next_ == MaskingRuleEntryStatus.WITHDRAWN
            case MaskingRuleEntryStatus.REJECTED:
                match next_:
                    case MaskingRuleEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.grace_days) * float(self.capacity), 2)

    def copy(self) -> MaskingRuleEntry:
        return MaskingRuleEntry(
            code=self.code,
            label=self.label,
            tags=self.tags,
            summary=self.summary,
            dataset_id=self.dataset_id,
            source=self.source,
            grace_days=self.grace_days,
            column=self.column,
            phone=self.phone,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_masking_rule_entry(code: str, label: str) -> MaskingRuleEntry:
    """Starts a masking rule entry in status proposed."""
    return MaskingRuleEntry(
        code=code,
        label=label,
        tags=[],
        summary="",
        dataset_id="",
        source="",
        grace_days=0,
        column="",
        phone="",
        capacity=0,
        status=MaskingRuleEntryStatus.PROPOSED,
    )


class MaskingRuleEntryRule(Protocol):
    """A rule a masking rule entry must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleEntry) -> list[str]: ...


@dataclass
class MaskingRuleEntryRequiredSummaryRule:
    message: str

    def check(self, item: MaskingRuleEntry) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleEntryCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleEntryRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleEntryAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: MaskingRuleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is unknown"]
        return []


@dataclass
class MaskingRuleEntryValidator:
    """Runs every rule of a masking rule entry."""

    rules: list[MaskingRuleEntryRule]

    def validate(self, item: MaskingRuleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_entry_validator() -> MaskingRuleEntryValidator:
    return MaskingRuleEntryValidator(
        rules=[MaskingRuleEntryRequiredSummaryRule(message="masking rule entry needs a value"), MaskingRuleEntryCodePrefixRule(prefix="X"), MaskingRuleEntryRequiredCodeRule(message="masking rule entry needs this field"), MaskingRuleEntryAllowedPhoneRule(allowed=["adaptive", "default", "rolling"])],
    )


@dataclass
class MaskingRuleEntryReport:
    """Totals of masking rule entries by source."""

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


def build_masking_rule_entry_report(
    title: str,
    items: list[MaskingRuleEntry],
    clock: Clock,
) -> MaskingRuleEntryReport:
    groups: dict[str, list[MaskingRuleEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MaskingRuleEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return MaskingRuleEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def masking_rule_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def masking_rule_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65150.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65150.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_consent_groups_for_entry(items: list[AdaptiveConsentGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_masking_rule_entries_from_group(items: list[AdaptiveConsentGroup]) -> list[MaskingRuleEntry]:
    out: list[MaskingRuleEntry] = []
    for item in items:
        derived = new_masking_rule_entry(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_masking_rule_entry(item: MaskingRuleEntry) -> str:
    return rolling_consent_claim_bucket(item.net_value())
